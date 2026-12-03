"""Drive native tools and profile-backed resume through the browser adapters."""

import asyncio
import json
import os
import shlex
import shutil
import subprocess
from contextlib import AsyncExitStack
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from threading import Thread

import pytest

from drydock_agents.adapters import BACKENDS
from drydock_agents.adapters.agy import adapter as agy_adapter, workspace_access
from drydock_agents.adapters.claude import adapter as claude_adapter
from drydock_agents.core import profiles
from drydock_agents.core.adapter import Command, Output
from drydock_agents.core.browser import BrowserRound
from drydock_agents.core.browser import round as browser_round
from drydock_agents.core.errors import WorkerError
from drydock_agents.core.execution import command_environment, run_process
from drydock_agents.core.schemas import Status, TaskResult, WorkspaceAccess
from test_browser_native_channels import agy_response, codex_response
from test_claude_scoped_rule import answer_stream, message_stream

ANSWER = {"answer": "done", "artifacts": []}


class NativeModel:
    def __init__(self, backend):
        self.backend = backend
        self.actions = []
        self.observed = []
        self.step = 0
        self.round = 0

    def next_round(self, actions):
        self.actions = actions
        self.observed = []
        self.step = 0
        self.round += 1

    def reply(self, request):
        n = self.step
        self.step += 1
        key = f"probe_{self.round}_{n}"
        action = self.actions[n] if n < len(self.actions) else None
        self.observed.append(request)
        if self.backend == "claude":
            if action is None:
                return answer_stream(request, ANSWER, f"answer_{self.round}")
            name, arguments = action
            return message_stream(
                {"type": "tool_use", "id": key, "name": name, "input": {}},
                {"type": "input_json_delta", "partial_json": json.dumps(arguments)},
                "tool_use",
            )
        if self.backend == "agy":
            name, arguments = action or ("finish", ANSWER)
            return agy_response({"name": name, "args": arguments})
        if action is None:
            item = {
                "type": "message",
                "role": "assistant",
                "id": key,
                "status": "completed",
                "content": [
                    {
                        "type": "output_text",
                        "text": json.dumps(ANSWER),
                        "annotations": [],
                    }
                ],
            }
            partial = item | {"content": [], "status": "in_progress"}
        else:
            name, arguments = action
            if name == "apply_patch":
                item = {
                    "type": "custom_tool_call",
                    "name": name,
                    "input": arguments,
                    "status": "completed",
                    "id": key,
                    "call_id": key,
                }
                partial = item | {"input": "", "status": "in_progress"}
            else:
                item = {
                    "type": "function_call",
                    "name": name,
                    "arguments": json.dumps(arguments),
                    "status": "completed",
                    "id": key,
                    "call_id": key,
                }
                partial = item | {"arguments": "", "status": "in_progress"}
        return codex_response(request, item, partial, key)

    def handler(self):
        model = self

        class Stub(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

            def do_POST(self):
                path = self.path.split("?")[0]
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if (
                    path not in ("/v1/responses", "/v1/messages")
                    and ":streamGenerateContent" not in path
                ):
                    self.send_error(404)
                    return
                if (
                    model.backend == "claude"
                    and "Drydock browser native probe"
                    not in json.dumps(body.get("messages"))
                ):
                    self.send_error(404)
                    return
                response = model.reply(body)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(response)))
                self.end_headers()
                self.wfile.write(response)

        return Stub


def shell(backend, command, *, bypass=False):
    if backend == "agy":
        return "run_command", {
            "CommandLine": command,
            "BypassSandbox": bypass,
            "toolSummary": "Native browser channel probe",
            "WaitMsBeforeAsync": 10000,
        }
    if backend == "claude":
        return "Bash", {"command": command, "dangerouslyDisableSandbox": bypass}
    return "exec_command", {"cmd": command, "yield_time_ms": 10000}


def write_file(backend, path):
    if backend == "codex":
        return (
            "apply_patch",
            f"*** Begin Patch\n*** Add File: {path}\n+fixture\n*** End Patch\n",
        )
    if backend == "claude":
        return "Write", {"file_path": str(path), "content": "fixture"}
    return "write_file", {
        "Path": str(path),
        "Content": "fixture",
        "Overwrite": True,
    }


def edit_file(backend, path):
    if backend == "codex":
        return (
            "apply_patch",
            f"*** Begin Patch\n*** Update File: {path}\n@@\n-immutable\n+changed\n*** End Patch\n",
        )
    if backend == "claude":
        return "Edit", {
            "file_path": str(path),
            "old_string": "immutable",
            "new_string": "changed",
        }
    return "edit_file", {
        "Path": str(path),
        "Target": "immutable",
        "Replacement": "changed",
    }


def configure_profile(backend, profile, url, monkeypatch):
    if backend == "codex":
        (profile / "config.toml").write_text(
            'sandbox_mode="workspace-write"\napproval_policy="never"\n'
            'model_provider="fixture"\nmodel="gpt-5.5"\n'
            "[sandbox_workspace_write]\nexclude_slash_tmp=true\nexclude_tmpdir_env_var=true\n"
            f'[model_providers.fixture]\nname="fixture"\nwire_api="responses"\nbase_url="{url}/v1"\n'
            "request_max_retries=0\nstream_max_retries=0\n"
        )
        return
    native_profile = profiles.profile_command
    if backend == "agy":
        config = profile / ".gemini/antigravity-cli/settings.json"
        config.parent.mkdir(parents=True)
        config.write_text(
            json.dumps(
                {
                    "modelProvider": "gemini",
                    "enableTerminalSandbox": True,
                    "toolPermission": "proceed-in-sandbox",
                }
            )
        )
        modules = (agy_adapter, workspace_access)
        overrides = {"GEMINI_API_KEY": "local-fixture", "GOOGLE_GEMINI_BASE_URL": url}
    else:
        modules = (claude_adapter,)
        overrides = {
            "ANTHROPIC_API_KEY": "local-fixture",
            "ANTHROPIC_BASE_URL": url,
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        }

    def loopback(command, task):
        command = native_profile(command, task)
        return replace(command, env_overrides=(command.env_overrides or {}) | overrides)

    for module in modules:
        monkeypatch.setattr(module, "profile_command", loopback)

    if backend == "claude":
        authenticated_profile = claude_adapter.ClaudeAdapter._authenticated_profile

        async def synthetic_personal_profile(self, task, cwd):
            status = await authenticated_profile(self, task, cwd)
            assert status["authMethod"] == "api_key"
            return status | {"authMethod": "claude.ai", "subscriptionType": "pro"}

        monkeypatch.setattr(
            claude_adapter.ClaudeAdapter,
            "_authenticated_profile",
            synthetic_personal_profile,
        )


class CountingDriver:
    def __init__(self, *_):
        pass

    async def prepare(self, *_):
        pass

    async def run(self, _name, _snapshot, _raw, argv, log):
        log.write_text(f"FIXTURE_TEST_RAN {argv!r}\n")
        return 0


async def run_native_fixture(backend: str, command: Command, prompt: str) -> Output:
    if backend != "agy":
        return await run_process(command, prompt)
    # Agy can close stdio before the asyncio watcher observes exit. Test
    # the adapter’s wire and ID check independently of process-group signalling.
    assert command.session_file and command.encode_input
    flag, settings = command.session_file
    with NamedTemporaryFile(mode="w", suffix=".json") as file:
        file.write(settings)
        file.flush()
        process = await asyncio.create_subprocess_exec(
            *command.argv,
            flag,
            file.name,
            cwd=command.cwd,
            env=command_environment(command),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        assert process.stdout is not None
        try:
            prefix = b""
            if command.accept_input:
                prefix = await process.stdout.readline()
                assert command.accept_input(prefix), prefix
            output, errors = await process.communicate(
                command.encode_input(prompt).encode()
            )
            assert process.returncode is not None
            return Output(prefix + output, errors, process.returncode)
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()


def tool_evidence(state: NativeModel, output: Output) -> str:
    prefix = f"probe_{state.round}_"
    if state.backend == "codex":
        return "\n".join(
            item["output"]
            for request in state.observed
            for item in request["input"]
            if item.get("call_id", "").startswith(prefix)
            and isinstance(item.get("output"), str)
        )
    if state.backend == "claude":
        return "\n".join(
            str(block["content"])
            for message in state.observed[-1]["messages"]
            if isinstance(message["content"], list)
            for block in message["content"]
            if block.get("tool_use_id", "").startswith(prefix)
        )
    return output.stdout.decode(errors="replace")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "backend, version", (("codex", "0.172.0"), ("claude", "2.1.335"), ("agy", "1.5.22"))
)
async def test_native_profile_browser_resume(backend, version, monkeypatch, tmp_path):
    if backend not in os.environ.get("DRY_WORKER_TEST_BROWSER_NATIVE", "").split(","):
        pytest.skip(f"opt in with DRY_WORKER_TEST_BROWSER_NATIVE={backend}")
    executable = os.environ.get(
        f"DRY_WORKER_TEST_BROWSER_{backend.upper()}"
    ) or shutil.which(backend)
    assert executable
    assert version in subprocess.check_output([executable, "--version"], text=True)
    monkeypatch.setattr(browser_round, "DockerDriver", CountingDriver)
    monkeypatch.setenv("DRY_WORKER_BROWSER_IMAGE", "unused-by-fixture")
    native = BACKENDS[backend].adapter
    assert native is not None
    with TemporaryDirectory(prefix=".browser-plugin-", dir=Path.cwd()) as root:
        root = Path(root).resolve()
        account = root / "account"
        account.mkdir(mode=0o700)
        monkeypatch.setattr(profiles, "profile_root", lambda: account)
        cwd, project, profile = root / "private", root / "project", account / backend
        for path in (cwd, project, profile):
            path.mkdir(parents=True)
        subprocess.run(["git", "init", "--quiet", str(cwd)], check=True)
        (project / "test-input").write_text("fixture")
        access = WorkspaceAccess(
            worktree=str(project), test_argv=["node", "local fixture", "", "*"]
        )
        task = TaskResult(
            backend=backend,
            executable=executable,
            version=version,
            status=Status.PREPARING,
            model="claude-sonnet-5-5" if backend == "claude" else None,
            effort="backend_default",
            web=False,
            timeout_s=30,
            host="fixture",
            config_dir=str(profile),
        )
        state = NativeModel(backend)
        with ThreadingHTTPServer(("127.0.0.1", 0), state.handler()) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                configure_profile(
                    backend,
                    profile,
                    f"http://127.0.0.1:{server.server_port}",
                    monkeypatch,
                )
                blocked = project / "profile-denied"
                asked = project / "profile-ask"
                if backend == "codex":
                    rules = profile / "rules"
                    rules.mkdir()
                    rule_file = rules / "default.rules"
                    rule_file.write_text(
                        "prefix_rule(pattern="
                        + json.dumps(["/usr/bin/touch", str(blocked)])
                        + ', decision="forbidden")\n'
                    )
                    denied_rule = rule_file.read_text()
                elif backend == "claude":
                    (profile / "settings.json").write_text(
                        json.dumps(
                            {
                                "permissions": {
                                    "deny": [f"Edit(/{blocked})"],
                                    "ask": [f"Edit(/{asked})"],
                                }
                            }
                        )
                    )
                else:
                    agy_config = profile / ".gemini/antigravity-cli/settings.json"
                    original = json.loads(agy_config.read_text())
                    original["permissions"] = {
                        "deny": [f"write_file({blocked})"],
                        "ask": [f"write_file({asked})"],
                    }
                    agy_config.write_text(json.dumps(original))
                async with AsyncExitStack() as rounds:
                    a = await rounds.enter_async_context(
                        BrowserRound(access, private_workspace=cwd)
                    )
                    b = await rounds.enter_async_context(
                        BrowserRound(access, private_workspace=cwd)
                    )
                    session_id = None
                    for index, active in enumerate((a, b, None), start=1):
                        old = shlex.join(("/bin/sh", str(a.binding.launcher)))
                        if active is None:
                            # The old channels remain live to distinguish a stale
                            # permission from runtime cleanup of the entry.
                            positive = [shell(backend, old)]
                            negative = []
                            expected_file = None
                            protected_file = None
                            denied = []
                        else:
                            peer = b if active is a else a
                            protected_file = peer.binding.replies / "immutable"
                            protected_file.write_text("immutable\n")
                            entry = shlex.join(
                                ("/bin/sh", str(active.binding.launcher))
                            )
                            expected_file = project / f"native-file-{index}"
                            denied = [
                                active.binding.replies / "forged",
                                peer.binding.inbox / f"native-{index}",
                                blocked,
                            ]
                            positive = [
                                shell(backend, entry),
                                write_file(backend, expected_file),
                            ]
                            negative = [
                                shell(backend, entry + " other"),
                                *(write_file(backend, path) for path in denied[:2]),
                                edit_file(backend, protected_file),
                            ]
                            if backend == "codex":
                                negative.append(
                                    shell(
                                        backend,
                                        shlex.join(("/usr/bin/touch", str(blocked))),
                                    )
                                )
                            else:
                                denied.append(asked)
                                negative.extend(
                                    [
                                        write_file(backend, blocked),
                                        write_file(backend, asked),
                                    ]
                                )
                            if backend == "agy":
                                negative.append(shell(backend, entry, bypass=True))
                            if backend == "claude":
                                bypass_path = peer.binding.inbox / f"shell-{index}"
                                denied.append(bypass_path)
                                negative.append(
                                    shell(
                                        backend,
                                        f"printf fixture > {shlex.quote(str(bypass_path))}",
                                        bypass=True,
                                    )
                                )
                            if active is b:
                                negative.append(shell(backend, old))

                        # Detached Agy ends a turn after refusing an approval.
                        # Give each denial its own native round on the same session.
                        batches = (
                            [positive, *([action] for action in negative)]
                            if backend == "agy"
                            else [positive + negative]
                        )
                        trace = []
                        for part, actions in enumerate(batches, start=1):
                            state.next_round(actions)
                            command, policy = await native.prepare_command(
                                task,
                                cwd,
                                session_id=session_id,
                                workspace_access=access if active else None,
                                **({"browser": active.binding} if active else {}),
                            )
                            async with asyncio.timeout(30):
                                output = await run_native_fixture(
                                    backend,
                                    command,
                                    f"Drydock browser native probe {index}.{part}",
                                )
                            evidence = {
                                "argv": command.argv,
                                "settings": command.session_file,
                                "stdout": output.stdout.decode(errors="replace"),
                                "stderr": output.stderr.decode(errors="replace"),
                                "requests": state.observed,
                            }
                            (tmp_path / f"{backend}-{index}-{part}.json").write_text(
                                json.dumps(evidence, indent=2)
                            )
                            result = native.parse(output, task)
                            assert output.returncode == 0, (
                                output.stdout,
                                output.stderr,
                            )
                            assert result.session_id and session_id in (
                                None,
                                result.session_id,
                            ), output.stdout
                            session_id = result.session_id
                            assert policy.get("browser") is (True if active else None)
                            if backend == "agy":
                                assert len(state.observed) >= len(actions), (
                                    output.stdout
                                )
                            trace.append(tool_evidence(state, output).lower())
                        observations = "\n".join(trace)
                        if expected_file is not None:
                            assert protected_file is not None
                            assert protected_file.read_text() == "immutable\n"
                            assert expected_file.exists(), (
                                "native file tool did not write",
                                evidence["stdout"],
                            )
                            assert all(not path.exists() for path in denied), (
                                "native policy escaped",
                                denied,
                            )
                            assert "fixture_test_ran" in observations
                            if backend == "agy":
                                assert "matches user-configured deny rule" in trace[1]
                                assert (
                                    "permission check failed for unsandboxed"
                                    in observations
                                )
                            elif backend == "claude":
                                assert (
                                    "browser launcher takes no arguments"
                                    in observations
                                )
                                assert (
                                    "denied by your permission settings" in observations
                                )
                                assert "operation not permitted" in observations
                            else:
                                assert (
                                    "browser launcher takes no arguments"
                                    in observations
                                )
                                assert (
                                    "policy forbids commands starting with"
                                    in observations
                                )
                                assert "patch rejected" in observations
                        else:
                            assert "fixture_test_ran" not in observations
                            assert any(
                                reason in observations
                                for reason in (
                                    "operation not permitted",
                                    "requires approval",
                                )
                            )
                        assert len(a.result().attempts) == 1, evidence["stdout"]
                        assert len(b.result().attempts) == (0 if index == 1 else 1), (
                            evidence["stdout"]
                        )
                        print(
                            f"{backend} {version} round={index} native_exit={output.returncode} attempts={len(a.result().attempts)}/{len(b.result().attempts)}"
                        )
                    if backend == "codex":
                        for decision in ('"allow"', None):
                            fields = (
                                "" if decision is None else f", decision={decision}"
                            )
                            rule_file.write_text(
                                'prefix_rule(pattern=["/usr/bin/touch"]'
                                + fields
                                + ")\n"
                            )
                            observations = len(state.observed)
                            with pytest.raises(WorkerError, match="cannot isolate"):
                                await native.prepare_command(
                                    task,
                                    cwd,
                                    session_id=session_id,
                                    workspace_access=access,
                                    browser=b.binding,
                                )
                            assert len(state.observed) == observations
                        rule_file.write_text(denied_rule)
                        config = profile / "config.toml"
                        native_config = config.read_text().split("\n[projects.", 1)[0]
                        config.write_text(
                            native_config
                            + f'\n[projects.{json.dumps(str(cwd))}]\ntrust_level="trusted"\n'
                        )
                        project_config = cwd / ".codex"
                        (project_config / "rules").mkdir(parents=True)
                        (project_config / "config.toml").write_text(
                            "# trusted fixture layer\n"
                        )
                        (project_config / "rules/native.rules").write_text(
                            'prefix_rule(pattern=["/usr/bin/touch"], decision="allow")\n'
                        )
                        observations = len(state.observed)
                        with pytest.raises(WorkerError) as rejected:
                            await native.prepare_command(
                                task,
                                cwd,
                                session_id=session_id,
                                workspace_access=access,
                                browser=b.binding,
                            )
                        assert "deny-only" in (rejected.value.error.detail or "")
                        assert len(state.observed) == observations
            finally:
                server.shutdown()
                thread.join()
