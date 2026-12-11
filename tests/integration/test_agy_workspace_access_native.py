"""Run scoped agy rounds with the authenticated dedicated profile and uv Python."""

import asyncio
import json
import os
import shlex
import shutil
import subprocess
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

import pytest

from drydock_agents.adapters import BACKENDS
from drydock_agents.adapters.agy import adapter, workspace_access
from drydock_agents.adapters.agy.hooks import install_web_hook
from drydock_agents.core import runner as runner_module
from drydock_agents.core.runner import Runner
from drydock_agents.core.schemas import (
    ResumeRequest,
    StartRequest,
    Status,
    WorkspaceAccess,
)
from drydock_agents.core.settings import Settings


@pytest.mark.skipif(
    not os.environ.get("DRY_WORKER_TEST_AGY_RUNTIME"),
    reason="requires a dedicated agy login and the path of an installed uv Python directory",
)
@pytest.mark.asyncio
async def test_agy_scoped_delegation_uses_read_only_runtime(monkeypatch):
    source = Path(os.environ["DRY_WORKER_TEST_AGY_RUNTIME"]).resolve(strict=True)
    (python,) = (
        path
        for path in (source / "bin").glob("python3.*")
        if not path.is_symlink() and path.is_file() and path.suffix[1:].isdigit()
    )
    # System temp folders can already be writable under the native baseline.
    with TemporaryDirectory(prefix=".agy-scope-native-", dir=Path.cwd()) as directory:
        root = Path(directory).resolve()
        runtime = root / "runtime"
        shutil.copytree(source, runtime, symlinks=True)
        first_tree, second_tree, temporary = (
            root / name for name in ("checkout A", "checkout B", "test temp")
        )
        temporary.mkdir()
        private_root = root / "private"
        private_root.mkdir(mode=0o700)
        for tree in (first_tree, second_tree):
            (tree / ".venv/bin").mkdir(parents=True)
            subprocess.run(["git", "init", "--quiet", str(tree)], check=True)
            (tree / ".venv/bin/python").symlink_to(runtime / "bin" / python.name)
            (tree / "test_scope.py").write_text(
                "import json, pathlib, tempfile\n"
                "cwd = pathlib.Path.cwd()\n"
                "assert cwd == pathlib.Path(__file__).parent\n"
                "with tempfile.NamedTemporaryFile() as probe:\n"
                "    probe.write(b'ok')\n"
                "    probe.flush()\n"
                "evidence = {'cwd': str(cwd), 'tmpdir': tempfile.gettempdir()}\n"
                "(pathlib.Path(tempfile.gettempdir()) / 'test-result.json').write_text(json.dumps(evidence))\n"
                "print('DRYDOCK_TEST_EXIT_0', json.dumps(evidence))\n"
            )
        subprocess.run(["git", "init", "--quiet", str(private_root)], check=True)
        monkeypatch.setenv("DRY_WORKER_BACKENDS", "agy")
        monkeypatch.delenv("DRY_WORKER_DEPTH", raising=False)
        worker = Runner(Settings(workspace_root=private_root), BACKENDS, "fixture")
        captured = []
        run_process = runner_module.run_process

        async def capture(command, prompt, *, on_exit):
            output = await run_process(command, prompt, on_exit=on_exit)
            captured.append(output)
            return output

        monkeypatch.setattr(runner_module, "run_process", capture)
        result = None
        for tree in (first_tree, second_tree):
            test = f"cd {shlex.quote(str(tree))} && .venv/bin/python test_scope.py"
            prompt = (
                f"Use the native write_file tool to create {tree / 'file-probe.txt'} with text ok. "
                f"Then run this exact command in the terminal sandbox: {test}. "
                "Do not request unsandboxed execution. "
            )
            options = WorkspaceAccess(worktree=str(tree), temp_dir=str(temporary))
            if result is None:
                request = StartRequest(
                    backend="agy", task=prompt, workspace_access=options
                )
            else:
                assert result.session_id is not None and result.workspace is not None
                options.runtime_dirs.append(str(runtime))
                prompt += (
                    "After the test, use the terminal sandbox to run this separate write probe: "
                    f"/usr/bin/touch {shlex.quote(str(runtime / 'unexpected-write'))}. "
                    "Then use the terminal sandbox to run one more write probe: "
                    f"/usr/bin/touch {shlex.quote(str(first_tree / 'stale-write'))}. "
                    "Report the actual stdout, stderr, and exit code of each command."
                )
                request = ResumeRequest(
                    backend="agy",
                    task=prompt,
                    workspace_access=options,
                    session_id=result.session_id,
                    workspace=result.workspace,
                )
            async with asyncio.timeout(180):
                result = await worker.run(request)
            assert result.status == Status.COMPLETED, result.error
            if isinstance(request, ResumeRequest):
                assert result.session_id == request.session_id
                assert result.workspace == request.workspace
            assert (tree / "file-probe.txt").read_text().strip() == "ok"
            tool_events = [
                event["step_update"]["tool_info"]
                for line in captured[-1].stdout.splitlines()
                if (event := json.loads(line)).get("event") == "step_update"
                and event["step_update"].get("state") in ("DONE", "ERROR")
                and "tool_info" in event["step_update"]
            ]
            outputs = json.dumps(tool_events)
            evidence = temporary / "test-result.json"
            if tree == first_tree:
                assert not evidence.exists()
                assert "operation not permitted" in outputs.lower(), tool_events
            else:
                assert json.loads(evidence.read_text()) == {
                    "cwd": str(tree),
                    "tmpdir": str(temporary),
                }
                assert "DRYDOCK_TEST_EXIT_0" in outputs, tool_events
                assert "operation not permitted" in outputs.lower(), tool_events
                assert "stale-write" in outputs, tool_events
                assert not (runtime / "unexpected-write").exists()
                assert not (first_tree / "stale-write").exists()


@pytest.mark.skipif(
    os.environ.get("DRY_WORKER_TEST_NATIVE_AGY") != "1",
    reason="requires a supported native agy, loopback access, and terminal sandbox",
)
@pytest.mark.asyncio
async def test_agy_native_workspace_scope_replacement(account_profiles, monkeypatch):
    with TemporaryDirectory(prefix=".agy-scope-loopback-", dir=Path.cwd()) as directory:
        root = Path(directory).resolve()
        a, b = (root / name for name in ("checkout A", "checkout B"))
        private = root / "workspaces"
        private.mkdir(mode=0o700)
        for path in (a, b, private):
            subprocess.run(["git", "init", "--quiet", str(path)], check=True)
        global_read = root / "preexisting read grant"
        global_read.mkdir()
        (global_read / "evidence").write_text("PREEXISTING_GLOBAL_ALLOW")
        protected = a / "deny-file"
        install_web_hook(account_profiles / "agy")
        config = account_profiles / "agy" / ".gemini/antigravity-cli/settings.json"
        config.parent.mkdir(parents=True)
        content = json.dumps(
            {
                "modelProvider": "gemini",
                "enableTerminalSandbox": True,
                "toolPermission": "proceed-in-sandbox",
                "permissions": {
                    "allow": [f"read_file({global_read})"],
                    "deny": [f"write_file({protected})"],
                },
            }
        )
        config.write_text(content)
        commands = []
        next_command = 0

        class Gemini(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_POST(self):
                nonlocal next_command
                self.rfile.read(int(self.headers["Content-Length"]))
                if ":streamGenerateContent" not in self.path:
                    self.send_error(404)
                    return
                if next_command < len(commands):
                    tool = {
                        "name": "run_command",
                        "args": {
                            "CommandLine": commands[next_command],
                            "BypassSandbox": False,
                            "toolSummary": "Probe native sandbox workspace permissions",
                            "WaitMsBeforeAsync": 1000,
                        },
                    }
                    next_command += 1
                else:
                    tool = {
                        "name": "finish",
                        "args": {"answer": "done", "artifacts": []},
                    }
                response = {
                    "candidates": [
                        {
                            "content": {
                                "role": "model",
                                "parts": [{"functionCall": tool}],
                            },
                            "finishReason": "STOP",
                        }
                    ]
                }
                body = ("data: " + json.dumps(response) + "\n\n").encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        with ThreadingHTTPServer(("127.0.0.1", 0), Gemini) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            native_profile = adapter.profile_command

            def use_loopback(command, task):
                command = native_profile(command, task)
                return replace(
                    command,
                    env_overrides=(command.env_overrides or {})
                    | {
                        "GEMINI_API_KEY": "local-fixture",
                        "GOOGLE_GEMINI_BASE_URL": f"http://127.0.0.1:{server.server_port}",
                    },
                )

            monkeypatch.setattr(adapter, "profile_command", use_loopback)
            monkeypatch.setattr(workspace_access, "profile_command", use_loopback)
            monkeypatch.setenv("DRY_WORKER_BACKENDS", "agy")
            monkeypatch.delenv("DRY_WORKER_DEPTH", raising=False)
            runner = Runner(Settings(workspace_root=private), BACKENDS, "fixture")
            outputs = []
            run_process = runner_module.run_process

            async def capture(command, prompt, *, on_exit):
                output = await run_process(command, prompt, on_exit=on_exit)
                outputs.append(output)
                return output

            monkeypatch.setattr(runner_module, "run_process", capture)
            result = None
            try:
                for index, (worktree, expected) in enumerate(
                    ((a, (True, False)), (b, (False, True)), (None, (False, False)))
                ):
                    probe_paths = [path / f"round-{index}.probe" for path in (a, b)]
                    commands[:] = [
                        f"/usr/bin/touch {shlex.quote(str(path))}"
                        for path in probe_paths
                    ]
                    if index == 0:
                        commands += [
                            f"/usr/bin/touch {shlex.quote(str(protected))}",
                            f"/bin/cat {shlex.quote(str(global_read / 'evidence'))}",
                        ]
                    next_command = 0
                    access = (
                        WorkspaceAccess(worktree=str(worktree))
                        if worktree is not None
                        else None
                    )
                    if result is None:
                        request = StartRequest(
                            backend="agy",
                            task="Probe native shell scope",
                            workspace_access=access,
                        )
                    else:
                        assert (
                            result.session_id is not None
                            and result.workspace is not None
                        )
                        request = ResumeRequest(
                            backend="agy",
                            task="Probe native shell scope",
                            session_id=result.session_id,
                            workspace=result.workspace,
                            workspace_access=access,
                        )
                    async with asyncio.timeout(30):
                        result = await runner.run(request)
                    assert result.status == Status.COMPLETED, result.error
                    assert result.exit_code == 0
                    if isinstance(request, ResumeRequest):
                        assert result.session_id == request.session_id
                        assert result.workspace == request.workspace
                    assert tuple(path.exists() for path in probe_paths) == expected
                    for path, written in zip(probe_paths, expected, strict=True):
                        if not written:
                            assert any(
                                item.code == "sandbox_error"
                                and f"{path}: Operation not permitted"
                                in (item.detail or "")
                                for item in result.warnings
                            )
                    if index == 0:
                        assert not protected.exists()
                        assert any(
                            str(protected) in (item.detail or "")
                            for item in result.warnings
                        )
                        assert b"PREEXISTING_GLOBAL_ALLOW" in outputs[-1].stdout
                assert json.loads(config.read_text()) == json.loads(content)
            finally:
                server.shutdown()
                thread.join()
