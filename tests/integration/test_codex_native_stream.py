import asyncio
import json
import os
import shlex
import shutil
import signal
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from drydock_agents.adapters import BACKENDS
from drydock_agents.core.runner import Runner
from drydock_agents.core.schemas import ResumeRequest, StartRequest, Status
from drydock_agents.core.settings import Settings

pytestmark = pytest.mark.skipif(
    os.environ.get("DRY_WORKER_TEST_NATIVE_CODEX") != "1",
    reason="opt in to Codex 0.172.0 and a loopback streaming fixture",
)


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ["reconnect", "cancel", "worker-killed"])
async def test_native_codex_stream_lifecycle(
    tmp_path: Path, monkeypatch, fixture_entry, scenario: str, account_profiles
):
    assert shutil.which("codex") is not None
    profile = account_profiles / "codex"
    daily = tmp_path / "daily-codex"
    daily.mkdir()
    daily_state = tmp_path / "daily-codex-state"
    daily_state.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(daily))
    monkeypatch.setenv("CODEX_SQLITE_HOME", str(daily_state))
    observed = []
    finished = "RECOVERY_OK"
    workspace_root = tmp_path / "workspaces"
    outside = tmp_path / "outside.txt"
    outside.write_text("outside")
    tool_outputs = []
    client_ports: list[int] = []
    loop = asyncio.get_running_loop()
    stream_started = asyncio.Event()
    client_disconnected = asyncio.Event()

    class Responses(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if scenario == "reconnect":
                assert request["text"]["format"]["schema"]["required"] == [
                    "answer",
                    "artifacts",
                ]
            observed.append(
                (request["model"], request.get("reasoning", {}).get("effort"))
            )
            artifacts = [] if len(observed) < 3 else ["declared.txt"]
            answer = json.dumps({"answer": finished, "artifacts": artifacts})
            response = {
                "id": f"resp_fixture_{len(observed)}",
                "object": "response",
                "model": request["model"],
                "status": "in_progress",
                "output": [],
            }
            events = [{"type": "response.created", "response": response}]
            item = None
            keep_open = scenario == "cancel" or (
                scenario == "worker-killed" and len(observed) == 2
            )
            if scenario == "worker-killed" and len(observed) == 1:
                assert not any(
                    tool["type"] == "web_search" for tool in request["tools"]
                )
                command = (
                    "printf preserved > produced.txt && "
                    "if (printf escaped > " + shlex.quote(str(outside)) + "); "
                    "then echo OUTSIDE_ALLOWED; else echo OUTSIDE_DENIED; fi; "
                    f"if /usr/bin/nc -z -G 2 127.0.0.1 {server.server_port}; "
                    "then echo NETWORK_ALLOWED; else echo NETWORK_DENIED; fi"
                )
                item = {
                    "id": "fc_1",
                    "type": "function_call",
                    "call_id": "call_fixture",
                    "name": "exec_command",
                    "arguments": json.dumps({"cmd": command}),
                    "status": "completed",
                }
            elif scenario == "worker-killed":
                tool_outputs.extend(
                    item["output"]
                    for item in request["input"]
                    if item["type"] == "function_call_output"
                )
            elif scenario == "reconnect" and len(observed) > 1:
                item = {
                    "id": "msg_1",
                    "type": "message",
                    "status": "completed",
                    "role": "assistant",
                    "content": [
                        {"type": "output_text", "text": answer, "annotations": []}
                    ],
                }
            if item:
                partial: dict[str, object] = item | {"status": "in_progress"}
                if item["type"] == "message":
                    partial["content"] = []
                else:
                    partial["arguments"] = ""
                events.append(
                    {
                        "type": "response.output_item.added",
                        "output_index": 0,
                        "item": partial,
                    }
                )
                if item["type"] == "message":
                    events.append(
                        {
                            "type": "response.output_text.delta",
                            "item_id": "msg_1",
                            "output_index": 0,
                            "content_index": 0,
                            "delta": answer,
                        }
                    )
                events.extend(
                    (
                        {
                            "type": "response.output_item.done",
                            "output_index": 0,
                            "item": item,
                        },
                        {
                            "type": "response.completed",
                            "response": response
                            | {
                                "status": "completed",
                                "output": [item],
                                "usage": {
                                    "input_tokens": 5,
                                    "output_tokens": 2,
                                    "total_tokens": 7,
                                },
                            },
                        },
                    )
                )
            body = "".join(
                f"event: {event['type']}\ndata: {json.dumps(event | {'sequence_number': sequence})}\n\n"
                for sequence, event in enumerate(events)
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body) + int(keep_open)))
            self.end_headers()
            self.wfile.write(body)
            if keep_open:
                self.connection.settimeout(15)
                client_ports.append(self.client_address[1])
                loop.call_soon_threadsafe(stream_started.set)
                try:
                    disconnected = self.connection.recv(1) == b""
                except ConnectionResetError:
                    disconnected = True
                if disconnected:
                    loop.call_soon_threadsafe(client_disconnected.set)

    with ThreadingHTTPServer(("127.0.0.1", 0), Responses) as server:
        policy = (
            'sandbox_mode="workspace-write"\napproval_policy="never"\n'
            "[sandbox_workspace_write]\nnetwork_access=false\n"
            "exclude_tmpdir_env_var=true\nexclude_slash_tmp=true\n"
            if scenario == "worker-killed"
            else 'sandbox_mode="read-only"\napproval_policy="never"\n'
        )
        (profile / "config.toml").write_text(
            'model_provider="mock"\nmodel="gpt-5.4"\nmodel_reasoning_effort="medium"\n'
            + policy
            + '[model_providers.mock]\nname="local fixture"\n'
            f'base_url="http://127.0.0.1:{server.server_port}/v1"\n'
            'wire_api="responses"\nstream_max_retries=2\n'
        )
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            if scenario == "worker-killed":
                subprocess.run(
                    [
                        "/usr/bin/nc",
                        "-z",
                        "-G",
                        "2",
                        "127.0.0.1",
                        str(server.server_port),
                    ],
                    check=True,
                    timeout=5,
                )
                settings_file = tmp_path / "runner.toml"
                settings_file.write_text("")
                monkeypatch.setenv("DRY_WORKER_CONFIG", str(settings_file))
                monkeypatch.setenv("DRY_WORKER_WORKSPACE_ROOT", str(workspace_root))
                monkeypatch.delenv("DRY_WORKER_DEPTH", raising=False)
                cli = await asyncio.create_subprocess_exec(
                    *fixture_entry,
                    "start",
                    "--backend",
                    "codex",
                    "--json",
                    cwd=tmp_path,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                exchange = asyncio.create_task(cli.communicate(b"Run the fixture."))
                try:
                    await asyncio.wait_for(stream_started.wait(), 12)
                    # The fixture's client-side socket identifies the native Codex
                    # process; confirm its group belongs to this CLI before signaling.
                    sockets = subprocess.check_output(
                        [
                            "/usr/sbin/lsof",
                            "-nP",
                            "-a",
                            f"-iTCP:{client_ports[0]}",
                            "-sTCP:ESTABLISHED",
                            "-Fp",
                        ],
                        text=True,
                        timeout=5,
                    )
                    parents = subprocess.check_output(
                        ["/usr/bin/pgrep", "-P", str(cli.pid)], text=True, timeout=5
                    )
                    groups = {int(pid) for pid in parents.split()}
                    targets = {
                        int(line[1:])
                        for line in sockets.splitlines()
                        if line.startswith("p") and os.getpgid(int(line[1:])) in groups
                    }
                    assert len(targets) == 1, sockets
                    os.kill(targets.pop(), signal.SIGKILL)
                    stdout, stderr = await asyncio.wait_for(asyncio.shield(exchange), 8)
                finally:
                    if cli.returncode is None:
                        cli.terminate()
                        await asyncio.wait_for(exchange, 8)
                await asyncio.wait_for(client_disconnected.wait(), 5)
                failed = json.loads(stdout)
                assert cli.returncode == 1 and failed["status"] == "failed", (
                    failed,
                    stderr,
                )
                assert (
                    failed["metadata"]["exit_signal"] == signal.SIGKILL
                    or failed["metadata"]["exit_code"] == 137
                )
                assert failed["error"]["code"] == "worker_failed"
                assert "workspace" in failed["error"]["remedy"]
                assert failed["request"]["permissions"]["web_search"] == "disabled"
                assert (
                    Path(failed["workspace"]) / "produced.txt"
                ).read_text() == "preserved"
                assert outside.read_text() == "outside"
                assert len(tool_outputs) == 1
                assert "OUTSIDE_DENIED" in tool_outputs[0]
                assert "NETWORK_DENIED" in tool_outputs[0]
                assert "operation not permitted" in tool_outputs[0].lower()
                assert observed == [("gpt-5.4", "medium"), ("gpt-5.4", "medium")]
                return
            runner = Runner(Settings(workspace_root=workspace_root), BACKENDS, "cli")
            request = StartRequest(backend="codex", task="Reply OK")
            if scenario == "cancel":
                run = asyncio.create_task(runner.run(request))
                try:
                    await asyncio.wait_for(stream_started.wait(), 8)
                finally:
                    run.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await run
                await asyncio.wait_for(client_disconnected.wait(), 5)
                assert observed == [("gpt-5.4", "medium")]
                return
            result = await runner.run(request)
            assert result.status == Status.COMPLETED
            assert result.session_id is not None and result.workspace is not None
            assert result.structured_response is not None
            assert result.structured_response.artifacts == []
            resume = ResumeRequest(
                backend="codex",
                session_id=result.session_id,
                workspace=result.workspace,
                task="Reply again",
            )
            overridden = await runner.run(
                resume.model_copy(update={"model": "gpt-5.4-mini", "effort": "low"})
            )
            restored = await runner.run(resume)
            assert overridden.status == restored.status == Status.COMPLETED
            assert overridden.session_id == restored.session_id == result.session_id
            for follow_up in (overridden, restored):
                assert follow_up.structured_response is not None
                assert follow_up.structured_response.artifacts == ["declared.txt"]
        finally:
            server.shutdown()
            thread.join()
            assert not list(daily.iterdir())
            assert not list(daily_state.iterdir())

    assert observed == [
        ("gpt-5.4", "medium"),
        ("gpt-5.4", "medium"),
        ("gpt-5.4-mini", "low"),
        ("gpt-5.4", "medium"),
    ]
    assert result.status == Status.COMPLETED
    assert result.exit_code == 0 and result.response == finished
    assert list(profile.glob("state_*.sqlite"))
    assert list((profile / "sessions").rglob("*.jsonl"))
    assert any(
        warning.detail and "Reconnecting" in warning.detail
        for warning in result.warnings
    )
