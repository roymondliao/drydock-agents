"""Opt-in native Claude and agy structured answers with loopback model fixtures."""

import asyncio
import json
import os
import shlex
import shutil
import subprocess
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest
from tasks_stdio import mcp_stdio
from test_claude_scoped_rule import answer_stream

from drydock_agents.adapters import BACKENDS
from drydock_agents.core.execution import run_process
from drydock_agents.core.schemas import (
    Status,
    TaskResult,
    WorkerRequest,
    WorkerResponse,
)

pytestmark = pytest.mark.skipif(
    os.getenv("DRY_WORKER_TEST_NATIVE_IO") != "1",
    reason="requires native Claude and agy executables and loopback access",
)


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["claude", "agy"])
async def test_native_worker_io_start_and_resume(
    backend, account_profiles, tmp_path, fixture_entry, monkeypatch
):
    executable = shutil.which(backend)
    assert executable
    adapter = BACKENDS[backend].adapter
    assert adapter
    profile = account_profiles / backend
    cwd = tmp_path / "worker"
    cwd.mkdir(mode=0o700)
    if backend == "agy":
        settings = profile / ".gemini/antigravity-cli/settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text(
            json.dumps({"modelProvider": "gemini", "permissions": {"deny": ["mcp(*)"]}})
        )

    observed = []
    stage = 0
    agy_requests = []
    answers = [
        {"answer": "Fixture first 🌱\n", "artifacts": []},
        {"answer": "Fixture follow-up 🌱\n", "artifacts": ["declared.txt"]},
    ]

    class LocalModel(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            answer = answers[stage]
            if self.path.split("?")[0] == "/v1/messages":
                names = [tool["name"] for tool in body.get("tools", [])]
                observed.append(
                    {
                        "tool": names,
                        "format": body.get("output_config", {}).get("format"),
                    }
                )
                reply = answer_stream(body, answer, f"toolu_structured_{stage}")
            elif ":streamGenerateContent" in self.path:
                agy_requests.append(body)
                if len(agy_requests) > stage + 1:
                    self.send_error(400, "Unexpected extra model request")
                    return
                candidate = {
                    "content": {
                        "role": "model",
                        "parts": [
                            {"text": "Round complete."},
                            {"functionCall": {"name": "finish", "args": answer}},
                        ],
                    },
                    "finishReason": "STOP",
                }
                reply = (
                    "data: " + json.dumps({"candidates": [candidate]}) + "\n\n"
                ).encode()
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

    with ThreadingHTTPServer(("127.0.0.1", 0), LocalModel) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}"
            if backend == "agy":
                # Inject the test provider only at the native executable boundary.
                # The production profile setup intentionally strips ambient API keys.
                bin_dir = tmp_path / "bin"
                bin_dir.mkdir()
                wrapper = bin_dir / "agy"
                wrapper.write_text(
                    "#!/bin/sh\nexport GEMINI_API_KEY=local-fixture\n"
                    f"export GOOGLE_GEMINI_BASE_URL={shlex.quote(url)}\n"
                    f'exec {shlex.quote(executable)} "$@"\n'
                )
                wrapper.chmod(0o700)
                monkeypatch.setenv(
                    "PATH", os.pathsep.join((str(bin_dir), os.environ["PATH"]))
                )
                monkeypatch.setenv("DRY_WORKER_BACKENDS", "agy")
                monkeypatch.setenv(
                    "DRY_WORKER_WORKSPACE_ROOT", str(tmp_path / "workspaces")
                )
                start = subprocess.run(
                    [*fixture_entry, "start", "--backend", "agy", "--json"],
                    cwd=cwd,
                    input="fixture turn 0",
                    text=True,
                    capture_output=True,
                    timeout=20,
                )
                assert start.returncode == 0, (start.stdout, start.stderr)
                first = json.loads(start.stdout)
                stage = 1
                async with mcp_stdio(fixture_entry, cwd) as mcp:
                    handle = await mcp.call_task(
                        "resume",
                        backend="agy",
                        task="fixture turn 1",
                        session_id=first["session_id"],
                        workspace=first["workspace"],
                    )
                    second = (await mcp.terminal(handle))["result"]["structuredContent"]
                if second["status"] != "completed":
                    print(json.dumps(second, ensure_ascii=False, indent=2))
                assert (
                    first["session_id"] and second["session_id"] == first["session_id"]
                ), second
                assert second["workspace"] == first["workspace"]
                for result, expected in zip((first, second), answers, strict=True):
                    assert result["status"] == "completed", result["error"]
                    assert result["exit_code"] == 0
                    assert result["structured_response"] == expected
                    assert result["response"] == expected["answer"]
                assert len(agy_requests) == 2
                for body in agy_requests:
                    (finish,) = [
                        fn
                        for group in body["tools"]
                        for fn in group.get("functionDeclarations", [])
                        if fn["name"] == "finish"
                    ]
                    assert (
                        finish["parametersJsonSchema"]
                        == WorkerResponse.model_json_schema()
                    )
                assert answers[0]["answer"].strip() in json.dumps(
                    agy_requests[1]["contents"], ensure_ascii=False
                )
                return
            overrides = {
                "ANTHROPIC_API_KEY": "local-fixture",
                "ANTHROPIC_BASE_URL": url,
                "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
                "DISABLE_AUTOUPDATER": "1",
            }
            session = None
            for stage, answer in enumerate(answers):
                task = TaskResult(
                    backend=backend,
                    executable=executable,
                    config_dir=str(profile),
                    host="native-fixture",
                    status=Status.RUNNING,
                    effort="backend_default",
                    web=False,
                    timeout_s=900,
                    round=1 if stage == 0 else None,
                )
                command, _ = adapter.command(task, cwd, session_id=session)
                command = replace(
                    command,
                    env_overrides=(command.env_overrides or {}) | overrides,
                    env_remove=frozenset(os.environ) - {"PATH", "TMPDIR", "LANG"},
                )
                message = WorkerRequest(task=f"fixture turn {stage}").message()
                output = await asyncio.wait_for(run_process(command, message), 20)
                native = adapter.parse(output, task)
                print(
                    backend,
                    "start" if not stage else "resume",
                    output.returncode,
                    type(native.candidate_response).__name__,
                    native.error,
                    observed[-1:] or [],
                )
                assert native.error is None, (output.stdout, output.stderr)
                candidate = native.candidate_response
                verified = (
                    WorkerResponse.model_validate_json(candidate)
                    if isinstance(candidate, str)
                    else WorkerResponse.model_validate(candidate)
                )
                assert verified.model_dump() == answer
                assert native.session_id and (
                    session is None or session == native.session_id
                )
                session = native.session_id
        finally:
            server.shutdown()
            thread.join()
    assert observed
