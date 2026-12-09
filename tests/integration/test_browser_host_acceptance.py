"""Run actual host Chromium through the installed wire and native adapters."""

import asyncio
import json
import os
import shlex
import shutil
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from zipfile import ZipFile

import pytest
from rich.text import Text
from tasks_stdio import mcp_stdio
from test_browser_contract import browser_dispatch as browser_dispatch
from test_browser_native_policy import ANSWER, NativeModel, configure_profile, shell

from drydock_agents.adapters import BACKENDS
from drydock_agents.core import profiles
from drydock_agents.core.runner import Runner
from drydock_agents.core.schemas import ResumeRequest, StartRequest, WorkspaceAccess
from drydock_agents.core.settings import Settings

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        os.environ.get("DRY_WORKER_TEST_HOST_BROWSER") != "1",
        reason="opt in to the project Playwright and a host Chromium installation",
    ),
]
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
HOST_PATH = os.environ.get("PATH", os.defpath)
BEFORE = '    document.querySelector("#result").textContent = "Login broken";'
AFTER = BEFORE.replace("broken", "ready")


def checkout(project):
    project.mkdir()
    shutil.copyfile(FIXTURES / "browser_e2e/index.html", project / "index.html")
    shutil.copyfile(FIXTURES / "browser_site.py", project / "browser_site.py")
    return project


def assert_attempts(result, project, codes, arguments=()):
    assert result["status"] == "completed" and result["metadata"]["exit_code"] == 0, (
        result
    )
    browser = result["browser_test"]
    assert browser["status"] == "passed", result
    assert [attempt["exit_code"] for attempt in browser["attempts"]] == codes
    for attempt in browser["attempts"]:
        log = Path(attempt["log_path"]).read_text()
        assert f"CWD={project} ARGV={list(arguments)!r}" in log
        label = "Login broken" if attempt["exit_code"] else "Login ready"
        assert f"LOGIN={label}" in log
        (artifact,) = attempt["artifacts"]
        with ZipFile(artifact) as trace:
            assert trace.testzip() is None
            assert any(path.endswith(".trace") for path in trace.namelist())


@pytest.mark.parametrize("backend", ("codex", "claude", "agy"))
async def test_native_worker_retries_real_host_browser(
    fixture_env, monkeypatch, backend
):
    if backend not in os.environ.get("DRY_WORKER_TEST_BROWSER_NATIVE", "").split(","):
        pytest.skip(f"opt in with DRY_WORKER_TEST_BROWSER_NATIVE={backend}")
    executable = os.environ.get(
        f"DRY_WORKER_TEST_BROWSER_{backend.upper()}"
    ) or shutil.which(backend, path=HOST_PATH)
    assert executable
    native = fixture_env / "bin" / backend
    native.unlink(missing_ok=True)
    native.symlink_to(Path(executable).resolve())
    monkeypatch.setenv("PATH", os.pathsep.join((os.environ["PATH"], HOST_PATH)))
    monkeypatch.setenv("DRY_WORKER_BACKENDS", backend)
    project = checkout(fixture_env / "native-project")
    page = project / "index.html"
    edit = {
        "codex": (
            "apply_patch",
            f"*** Begin Patch\n*** Update File: {page}\n@@\n-{BEFORE}\n+{AFTER}\n*** End Patch\n",
        ),
        "claude": (
            "Edit",
            {"file_path": str(page), "old_string": BEFORE, "new_string": AFTER},
        ),
        "agy": (
            "write_file",
            {
                "Path": str(page),
                "Content": page.read_text().replace(BEFORE, AFTER),
                "Overwrite": True,
            },
        ),
    }[backend]

    with TemporaryDirectory(prefix=".host-browser-policy-", dir=Path.cwd()) as root:
        account = Path(root).resolve() / "account"
        account.mkdir(mode=0o700)
        profile = account / backend
        profile.mkdir(mode=0o700)
        monkeypatch.setattr(profiles, "profile_root", lambda: account)
        invocations = []

        class LoginModel(NativeModel):
            def reply(self, request):
                if self.step == 0 and self.round <= 2:
                    (launcher,) = (account / "browser").glob("channel-*/request.sh")
                    command = shlex.join(("/bin/sh", str(launcher)))
                    assert command in json.dumps(request)
                    invocations.append(launcher)
                    self.actions = (
                        [shell(backend, command), edit, shell(backend, command)]
                        if self.round == 1
                        else [shell(backend, command)]
                    )
                return super().reply(request)

        model = LoginModel(backend)
        runner = Runner(
            Settings(workspace_root=fixture_env / "workspaces"), BACKENDS, "fixture"
        )
        request = StartRequest(
            backend=backend,
            model="claude-sonnet-5-5" if backend == "claude" else None,
            task="Drydock browser native probe. Fix the broken login button.",
            browser=True,
            workspace_access=WorkspaceAccess(
                worktree=str(project), test_argv=[sys.executable, "browser_site.py"]
            ),
        )
        with ThreadingHTTPServer(("127.0.0.1", 0), model.handler()) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                configure_profile(
                    backend,
                    profile,
                    f"http://127.0.0.1:{server.server_port}",
                    monkeypatch,
                )
                model.next_round([])
                async with asyncio.timeout(45):
                    first = await runner.run(request)
                assert_attempts(first.result().model_dump(), project, [1, 0])
                assert (
                    first.structured_response
                    and first.structured_response.model_dump() == ANSWER
                )
                assert first.session_id and first.workspace
                evidence = json.dumps(model.observed)
                assert (
                    "LOGIN=Login broken" in evidence and "LOGIN=Login ready" in evidence
                )
                model.next_round([])
                followup = ResumeRequest(
                    **request.model_dump(),
                    session_id=first.session_id,
                    workspace=first.workspace,
                )
                async with asyncio.timeout(45):
                    second = await runner.run(followup)
                assert_attempts(second.result().model_dump(), project, [0])
                assert (
                    first.session_id == second.session_id
                    and first.workspace == second.workspace
                )
                assert len(set(invocations)) == 2 and all(
                    not entry.exists() for entry in invocations
                )

                model.next_round([])
                plain = followup.model_copy(
                    update={"browser": False, "workspace_access": None}
                )
                async with asyncio.timeout(30):
                    omitted = await runner.run(plain)
                assert omitted.status == "completed", omitted.model_dump()
                assert (
                    omitted.browser_test is None
                    and omitted.session_id == first.session_id
                )
            finally:
                await runner.shutdown()
                server.shutdown()
                thread.join()


async def test_installed_host_browser_cli_and_mcp(
    browser_dispatch, fixture_env, monkeypatch
):
    wheel = os.environ.get("DRY_WORKER_TEST_WHEEL_VENV")
    if not wheel:
        pytest.skip("set DRY_WORKER_TEST_WHEEL_VENV to a clean wheel installation")
    venv = Path(wheel).resolve(strict=True)
    entry = str(venv / "bin" / "dry-worker")
    for operation in ("start", "resume"):
        help_text = subprocess.check_output(
            [entry, operation, "--help"], cwd=fixture_env, text=True, timeout=10
        )
        help_text = Text.from_ansi(help_text).plain
        assert "--browser" in help_text and "runner's host" in help_text
    subprocess.run(
        [
            str(venv / "bin/python"),
            "-I",
            "-c",
            """
import importlib.metadata
import importlib.resources
import json
import subprocess
import sys
from pathlib import Path
from drydock_agents.core.browser import host
from drydock_agents.interfaces import mcp_server

distribution = importlib.metadata.distribution("drydock-agents")
assert json.loads(distribution.read_text("direct_url.json"))["url"].endswith(".whl")
for module in (host, mcp_server):
    assert Path(module.__file__).is_relative_to(sys.prefix)
resource = importlib.resources.files(host.__package__) / "request.sh"
with importlib.resources.as_file(resource) as launcher:
    assert launcher.read_bytes() == Path(sys.argv[1]).read_bytes()
    rejected = subprocess.run(["/bin/sh", str(launcher), "extra"], capture_output=True)
    assert rejected.returncode == 64
""",
            str(FIXTURES.parents[1] / "src/drydock_agents/core/browser/request.sh"),
        ],
        cwd=fixture_env,
        check=True,
        timeout=15,
    )
    bootstrap = fixture_env / "bootstrap"
    bootstrap.mkdir()
    (bootstrap / "sitecustomize.py").write_text(
        """
import os
import sys
sys.path.insert(0, os.environ["FIXTURE_BROWSER_MODULES"])
from browser_dispatch import install
install()
"""
    )
    monkeypatch.setenv("PYTHONPATH", str(bootstrap))
    monkeypatch.setenv("PATH", os.pathsep.join((os.environ["PATH"], HOST_PATH)))
    monkeypatch.setenv("DRY_WORKER_BACKENDS", "claude")
    monkeypatch.setenv("FIXTURE_BROWSER_ACTIONS", '["run","fix-html","run"]')

    a, b = (checkout(fixture_env / name) for name in ("installed A", "installed B"))
    for project in (a, b):
        subprocess.run(["git", "init", "--quiet", str(project)], check=True)
    wrapper = b / "test-e2e"
    wrapper.write_text(
        "#!/bin/sh\n"
        '[ "$#" = 3 ] && [ "$1" = "spaced arg" ] && [ "$2" = "" ] && [ "$3" = "*" ] || exit 42\n'
        f'exec {shlex.quote(sys.executable)} ./browser_site.py b "$@"\n'
    )
    wrapper.chmod(0o700)
    argv_a = [sys.executable, "browser_site.py", "a"]
    argv_b = ["./test-e2e", "spaced arg", "", "*"]
    observed = []

    class Site(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def do_GET(self):
            project = {"/a": a, "/b": b}.get(self.path)
            if project is None:
                self.send_error(404)
                return
            page = (project / "index.html").read_bytes()
            observed.append((self.path, b"Login ready" in page))
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(page)

    def prepare(project):
        page = project / "index.html"
        page.write_text(page.read_text().replace(AFTER, BEFORE))

    def cli(operation, project, argv, **binding):
        prepare(project)
        flags = [
            item
            for key, value in binding.items()
            for item in (f"--{key.replace('_', '-')}", value)
        ]
        result = subprocess.run(
            [
                entry,
                operation,
                "--backend",
                "claude",
                "--browser",
                "--json",
                "--worktree",
                str(project),
                "--test-argv-json",
                json.dumps(argv),
                *flags,
            ],
            cwd=fixture_env,
            input=b"Fix the host login test.",
            capture_output=True,
            timeout=30,
        )
        return result, json.loads(result.stdout)

    def binding(result):
        return {key: result[key] for key in ("session_id", "workspace")}

    async def remote(mcp, operation, project, argv, **previous):
        prepare(project)
        handle = await mcp.call_task(
            operation,
            backend="claude",
            task="Fix the host login test.",
            browser=True,
            workspace_access={"worktree": str(project), "test_argv": argv},
            **previous,
        )
        terminal = await mcp.terminal(handle, timeout=30)
        assert terminal["status"] == "completed"
        return terminal["result"]["structuredContent"]

    with ThreadingHTTPServer(("127.0.0.1", 0), Site) as site:
        monkeypatch.setenv(
            "BROWSER_FIXTURE_BASE_URL", f"http://127.0.0.1:{site.server_port}"
        )
        thread = Thread(target=site.serve_forever, daemon=True)
        thread.start()
        try:
            async with mcp_stdio([entry], fixture_env) as mcp:
                tools = (await mcp.request("tools/list", {}))["result"]["tools"]
                for name in ("start", "resume"):
                    (tool,) = (tool for tool in tools if tool["name"] == name)
                    assert "runner's host permissions" in tool["description"]
                started, first = await asyncio.to_thread(cli, "start", a, argv_a)
                assert started.returncode == 0, started.stderr
                second = await remote(mcp, "resume", b, argv_b, **binding(first))
                third = await remote(mcp, "start", a, argv_a)
                resumed, fourth = await asyncio.to_thread(
                    cli, "resume", b, argv_b, **binding(third)
                )
                assert resumed.returncode == 0, resumed.stderr
                handle = await mcp.start(
                    backend="claude", task="Ordinary installed dispatch."
                )
                plain = (await mcp.terminal(handle))["result"]["structuredContent"]
                assert plain["status"] == "completed" and "browser_test" not in plain
        finally:
            site.shutdown()
            thread.join()

    assert binding(first) == binding(second)
    assert binding(third) == binding(fourth)
    assert observed == [("/a", False), ("/a", True), ("/b", False), ("/b", True)] * 2
    for result, project in ((first, a), (second, b), (third, a), (fourth, b)):
        assert_attempts(
            result, project, [1, 0], ["a"] if project == a else ["b", *argv_b[1:]]
        )
    assert not list((browser_dispatch / "browser").glob("channel-*"))
    launches = fixture_env / "rejected-launches"
    monkeypatch.setenv("FIXTURE_LAUNCH_LOG", str(launches))
    wrapper.chmod(0o600)
    for expected in ("browser_runtime_unavailable", "browser_policy_unavailable"):
        if expected == "browser_policy_unavailable":
            wrapper.chmod(0o700)
            monkeypatch.setenv("FIXTURE_BROWSER_POLICY_FAIL", "1")
        rejected, local = await asyncio.to_thread(cli, "start", b, argv_b)
        assert rejected.returncode == 1, rejected.stderr
        async with mcp_stdio([entry], fixture_env) as mcp:
            refusal = await remote(mcp, "start", b, argv_b)
        assert local["error"] == refusal["error"]
        assert local["error"]["code"] == expected
        assert (
            local["browser_test"]
            == refusal["browser_test"]
            == {
                "status": "not_run",
                "attempts": [],
            }
        )
    assert not launches.exists()
