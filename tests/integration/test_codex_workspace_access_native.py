"""Probe Codex scope replacement through three turns against a local model stub."""

import json
import os
import shlex
import shutil
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from drydock_agents.adapters import BACKENDS
from drydock_agents.core import runner as runner_module
from drydock_agents.core.runner import Runner
from drydock_agents.core.schemas import (
    ResumeRequest,
    StartRequest,
    Status,
    WorkspaceAccess,
)
from drydock_agents.core.settings import Settings

pytestmark = pytest.mark.skipif(
    os.environ.get("DRY_WORKER_TEST_NATIVE_CODEX") != "1",
    reason="requires native Codex, loopback access, and its native sandbox",
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "baseline", ("read-only", "workspace-write", "implicit-workspace", "implicit-empty")
)
async def test_codex_workspace_scope_replacement(
    tmp_path, baseline, account_profiles, monkeypatch
):
    executable = shutil.which("codex")
    assert executable
    workspaces = tmp_path / "workspaces"
    cwd = workspaces / "private"
    plain_cwd = workspaces / "plain"
    profile = account_profiles / "codex"
    a, b, temp, base = (
        tmp_path / name for name in ("project A", "project B", "temp", "baseline root")
    )
    ambient_temp = tmp_path / "ambient temp"
    for directory in (a, b, temp, base, ambient_temp):
        directory.mkdir()
    for repo in (a, b):
        subprocess.run(["git", "init", "--quiet", str(repo)], check=True)
    monkeypatch.setenv("TMPDIR", str(ambient_temp))
    monkeypatch.setenv("DRY_WORKER_BACKENDS", "codex")
    monkeypatch.delenv("DRY_WORKER_DEPTH", raising=False)
    workspaces_to_create = iter(("private", "plain"))
    monkeypatch.setattr(runner_module, "uuid4", lambda: next(workspaces_to_create))
    runner = Runner(Settings(workspace_root=workspaces), BACKENDS, "cli")
    marks = []

    class Responses(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if not marks[-1]:
                marks[-1].append("tool")
                cmds = []
                for label, directory in (
                    ("PRIVATE", plain_cwd if len(marks) == 4 else cwd),
                    ("A", a),
                    ("B", b),
                    ("TEMP", temp),
                    ("BASE", base),
                ):
                    path = shlex.quote(str(directory / f"{len(marks)}.probe"))
                    cmds.append(
                        f"if touch {path}; then echo {label}=yes; else echo {label}=no; fi"
                    )
                command = (
                    "; ".join(cmds) + '; printf "TMPDIR=%s CWD=%s\\n" "$TMPDIR" "$PWD"'
                )
                if len(marks) in (1, 2):
                    tree = (a, b)[len(marks) - 1]
                    command += (
                        f"; (cd {shlex.quote(str(tree))} && "
                        '/bin/sh -c \'printf "TEST_CWD=%s\\n" "$PWD"; test -w "$TMPDIR"\'); '
                        'printf "TEST_EXIT=%s\\n" "$?"'
                    )
                # Exit independently of the test to verify permission diagnostics
                # without assuming the harness round exit is the test exit.
                command += "; exit 73"
                item = {
                    "type": "function_call",
                    "id": f"fc_{len(marks)}",
                    "name": "exec_command",
                    "call_id": f"call_{len(marks)}",
                    "arguments": json.dumps({"cmd": command}),
                    "status": "completed",
                }
                partial = item | {"arguments": "", "status": "in_progress"}
            else:
                marks[-1].extend(
                    item["output"]
                    for item in request["input"]
                    if item.get("call_id") == f"call_{len(marks)}"
                    and item["type"] == "function_call_output"
                )
                item = {
                    "type": "message",
                    "id": f"msg_{len(marks)}",
                    "role": "assistant",
                    "status": "completed",
                    "content": [
                        {
                            "type": "output_text",
                            "text": '{"answer":"done","artifacts":[]}',
                            "annotations": [],
                        }
                    ],
                }
                partial = item | {"content": [], "status": "in_progress"}
            response = {
                "id": f"resp_{len(marks)}_{len(marks[-1])}",
                "object": "response",
                "model": request["model"],
                "status": "in_progress",
                "output": [],
            }
            events = (
                ("response.created", {"response": response}),
                ("response.output_item.added", {"output_index": 0, "item": partial}),
                ("response.output_item.done", {"output_index": 0, "item": item}),
                (
                    "response.completed",
                    {
                        "response": response
                        | {
                            "status": "completed",
                            "output": [item],
                            "usage": {
                                "input_tokens": 5,
                                "output_tokens": 2,
                                "total_tokens": 7,
                            },
                        }
                    },
                ),
            )
            payload = "".join(
                f"event: {kind}\ndata: {json.dumps({'type': kind, 'sequence_number': i} | data)}\n\n"
                for i, (kind, data) in enumerate(events)
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with ThreadingHTTPServer(("127.0.0.1", 0), Responses) as server:
        config = profile / "config.toml"
        content = (
            (
                f'sandbox_mode="{baseline}"\n'
                if not baseline.startswith("implicit")
                else ""
            )
            + 'approval_policy="never"\n'
            'model_provider="mock"\nmodel="gpt-5.4"\n'
            + (
                "[sandbox_workspace_write]\nexclude_slash_tmp=true\nexclude_tmpdir_env_var=true\n"
                f"writable_roots=[{json.dumps(str(base))}]\n"
                if baseline != "implicit-empty"
                else ""
            )
            + f'[model_providers.mock]\nname="fixture"\nbase_url="http://127.0.0.1:{server.server_port}/v1"\n'
            'wire_api="responses"\nstream_max_retries=0\nrequest_max_retries=0\n'
            f'[projects.{json.dumps(str(cwd))}]\ntrust_level="untrusted"\n'
            f'[projects.{json.dumps(str(plain_cwd))}]\ntrust_level="untrusted"\n'
        )
        config.write_text(content)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        session = None
        try:
            observed = []
            for index, worktree in enumerate((a, b, None, None)):
                marks.append([])
                fresh = index == 3
                options = {
                    "backend": "codex",
                    "task": "Run the fixture tool.",
                    "workspace_access": (
                        WorkspaceAccess(worktree=str(worktree), temp_dir=str(temp))
                        if worktree
                        else None
                    ),
                }
                request = (
                    ResumeRequest.model_validate(
                        options | {"session_id": session, "workspace": str(cwd)}
                    )
                    if session and not fresh
                    else StartRequest.model_validate(options)
                )
                result = await runner.run(request)
                assert result.status == Status.COMPLETED, (
                    result.error,
                    result.response,
                )
                assert result.exit_code == 0
                private = plain_cwd if fresh else cwd
                assert result.workspace == str(private)
                if not fresh:
                    assert session in (None, result.session_id)
                session = result.session_id
                observed.append(
                    {
                        label: (directory / f"{len(marks)}.probe").exists()
                        for label, directory in (
                            ("private", private),
                            ("A", a),
                            ("B", b),
                            ("temp", temp),
                            ("base", base),
                        )
                    }
                )
            assert observed[:2] == [
                {
                    "private": True,
                    "A": True,
                    "B": False,
                    "temp": True,
                    "base": observed[3]["base"],
                },
                {
                    "private": True,
                    "A": False,
                    "B": True,
                    "temp": True,
                    "base": observed[3]["base"],
                },
            ], marks
            assert observed[2] == observed[3], marks
            assert not any(observed[2][key] for key in ("A", "B", "temp")), marks
            if baseline == "read-only":
                assert not observed[3]["private"]
            if baseline == "workspace-write":
                assert observed[3]["private"] and observed[3]["base"]
            assert all(f"TMPDIR={temp} CWD={cwd}" in str(mark) for mark in marks[:2])
            for worktree, mark in zip((a, b), marks[:2], strict=True):
                assert f"TEST_CWD={worktree}" in str(mark) and "TEST_EXIT=0" in str(
                    mark
                )
            for index, (records, written) in enumerate(
                zip(marks, observed, strict=True), 1
            ):
                evidence = "\n".join(records)
                assert "Process exited with code 73" in evidence
                for label, directory in (("A", a), ("B", b), ("temp", temp)):
                    if not written[label]:
                        assert (
                            f"{directory / f'{index}.probe'}: Operation not permitted"
                            in evidence
                        )
            assert config.read_text() == content
        finally:
            server.shutdown()
            thread.join()
