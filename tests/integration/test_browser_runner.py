"""Exercise Runner teardown against real Docker and a native browser binding."""

import asyncio
import json
import os
import shlex
import shutil
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from zipfile import ZipFile

import pytest
from fixtures.browser_dispatch import DispatchAdapter
from test_browser_native_policy import ANSWER, NativeModel, configure_profile, shell
from test_browser_runtime import FIXTURE, IMAGE, docker_required

from drydock_agents.adapters import BACKENDS
from drydock_agents.core import profiles, runner as runner_module
from drydock_agents.core.adapter import Command
from drydock_agents.core.browser import BrowserRound
from drydock_agents.core.browser.docker import DockerDriver
from drydock_agents.core.discovery import Backend
from drydock_agents.core.execution import run_process
from drydock_agents.core.runner import Runner
from drydock_agents.core.schemas import ResumeRequest, StartRequest, WorkspaceAccess
from drydock_agents.core.settings import Settings

pytestmark = [pytest.mark.asyncio, docker_required]
HOST_HOME = profiles.account_home()
HOST_PATH = os.environ.get("PATH", os.defpath)


@pytest.fixture
def host_profile(fixture_env, monkeypatch):
    with TemporaryDirectory(prefix=".browser-runner-", dir=Path.cwd()) as host:
        profile = Path(host).resolve() / "account"
        profile.mkdir(mode=0o700)
        for backend in ("claude", "codex", "agy"):
            (profile / backend).mkdir(mode=0o700)
        monkeypatch.setattr(profiles, "profile_root", lambda: profile)
        monkeypatch.setattr(profiles, "account_home", lambda: HOST_HOME)
        monkeypatch.setenv("PATH", os.pathsep.join((os.environ["PATH"], HOST_PATH)))
        monkeypatch.setenv("DRY_WORKER_BROWSER_IMAGE", IMAGE)
        yield profile


def checkout(fixture_env, name, *, ready=False):
    project = fixture_env / name
    project.mkdir()
    for filename in ("index.html", "login.cjs"):
        shutil.copyfile(FIXTURE / filename, project / filename)
    if ready:
        page = project / "index.html"
        page.write_text(page.read_text().replace("Login broken", "Login ready"))
    return project


def read_trace(path):
    with ZipFile(path) as archive:
        assert archive.testzip() is None
        assert any(item.endswith(".trace") for item in archive.namelist())


async def test_runner_rejects_image_without_chromium_before_worker(
    fixture_env, host_profile, monkeypatch
):
    image = os.environ.get("DRY_WORKER_TEST_NO_CHROMIUM_IMAGE")
    if not image:
        pytest.skip(
            "set DRY_WORKER_TEST_NO_CHROMIUM_IMAGE to a loaded Node image without Chromium"
        )
    launches = fixture_env / "launches"
    monkeypatch.setenv("DRY_WORKER_BROWSER_IMAGE", image)
    monkeypatch.setenv("DRY_WORKER_BACKENDS", "claude")
    monkeypatch.setenv("FIXTURE_LAUNCH_LOG", str(launches))
    project = checkout(fixture_env, "no-browser")
    runner = Runner(
        Settings(workspace_root=fixture_env / "workspaces"),
        {"claude": Backend("claude", DispatchAdapter())},
        "fixture",
    )
    result = await runner.run(
        StartRequest(
            backend="claude",
            task="Only start a worker when Chromium is available",
            browser=True,
            workspace_access=WorkspaceAccess(
                worktree=str(project), test_argv=["node", "login.cjs"]
            ),
        )
    )
    assert result.status == "failed" and result.error
    assert result.error.code == "browser_runtime_unavailable"
    assert "Chromium is unavailable" in (result.error.detail or "")
    assert result.browser_test and result.browser_test.status == "not_run"
    assert not result.browser_test.attempts
    assert result.exit_code is None and not launches.exists()
    assert not list((host_profile / "browser").glob("staging-*"))


@pytest.mark.parametrize("end", ("cancel", "timeout", "shutdown"))
async def test_runner_reaps_browser_container(
    fixture_env, host_profile, monkeypatch, end
):
    scopes = []
    active_tests = {}
    original_run = DockerDriver.run

    class ObserveRound(BrowserRound):
        async def __aenter__(self):
            await super().__aenter__()
            scopes.append((self, self.binding))
            return self

    async def observe(driver, name, snapshot, raw, argv, log):
        if (snapshot / "block").exists():
            active_tests[name] = (driver, log)
        return await original_run(driver, name, snapshot, raw, argv, log)

    monkeypatch.setattr(runner_module, "BrowserRound", ObserveRound)
    monkeypatch.setattr(DockerDriver, "run", observe)
    monkeypatch.setenv("DRY_WORKER_BACKENDS", "claude")
    monkeypatch.setenv("FIXTURE_BROWSER_ACTIONS", '["run","block","run"]')
    project = checkout(fixture_env, "active", ready=True)
    (project / "run.sh").write_text(
        "if [ -f block ]; then echo container-active; exec sleep 120; fi\n"
        "exec node login.cjs\n"
    )
    runner = Runner(
        Settings(workspace_root=fixture_env / "workspaces"),
        {"claude": Backend("claude", DispatchAdapter())},
        "fixture",
    )
    request = StartRequest(
        backend="claude",
        task="Test browser cleanup",
        browser=True,
        workspace_access=WorkspaceAccess(
            worktree=str(project), test_argv=["/bin/sh", "run.sh"]
        ),
    )
    if end == "timeout":
        request = request.model_copy(update={"timeout_s": 8})
    dispatch = asyncio.create_task(runner.run(request))
    other = None
    try:
        async with asyncio.timeout(20):
            while not any(
                log.exists() and "container-active" in log.read_text()
                for _, log in active_tests.values()
            ):
                assert not dispatch.done()
                await asyncio.sleep(0.02)
        scope, binding = scopes[0]
        assert binding.launcher.exists()
        [(name, (driver, _))] = active_tests.items()
        assert (await driver._call("container", "inspect", name)).returncode == 0

        if end == "cancel":
            sibling = checkout(fixture_env, "sibling", ready=True)
            monkeypatch.setenv("FIXTURE_BROWSER_ACTIONS", '["run"]')
            other = asyncio.create_task(
                runner.run(
                    request.model_copy(
                        update={
                            "workspace_access": WorkspaceAccess(
                                worktree=str(sibling), test_argv=["node", "login.cjs"]
                            ),
                        }
                    )
                )
            )
            async with asyncio.timeout(20):
                while len(scopes) != 2:
                    assert not other.done()
                    await asyncio.sleep(0.02)
            dispatch.cancel()
        elif end == "shutdown":
            await runner.shutdown()
            assert runner.closing

        if end == "timeout":
            result = await dispatch
            assert result.status == "timed_out" and result.error is not None
            assert result.error.code == "execution_timeout"
            assert result.browser_test == scope.result()
        else:
            with pytest.raises(asyncio.CancelledError):
                await dispatch
        if other is not None:
            sibling_result = await other
            assert sibling_result.status == "completed"
            assert (
                sibling_result.browser_test
                and sibling_result.browser_test.status == "passed"
            )
        first, last = scope.result().attempts
        assert first.status == "passed"
        read_trace(first.artifacts[0])
        assert last.status == ("timed_out" if end == "timeout" else "cancelled")
        assert last.exit_code is None
        assert not binding.inbox.parent.exists()
        inspect_config = host_profile / "inspect-config"
        inspect_config.mkdir(mode=0o700)
        removed = await run_process(
            Command(
                (
                    driver._cli[0],
                    "--config",
                    str(inspect_config),
                    "--host",
                    driver._cli[-1],
                    "container",
                    "inspect",
                    name,
                ),
                host_profile,
                env_overrides=driver._env,
                env_remove=frozenset(os.environ),
            )
        )
        assert removed.returncode == 1 and b"No such container" in removed.stderr
        assert not list((host_profile / "browser").glob("staging-*"))
    finally:
        await runner.shutdown()
        await asyncio.gather(
            *(task for task in (dispatch, other) if task is not None),
            return_exceptions=True,
        )


@pytest.mark.parametrize("backend", ("codex", "claude", "agy"))
async def test_native_runner_browser_retry_and_resume(
    fixture_env, host_profile, monkeypatch, backend
):
    if backend not in os.environ.get("DRY_WORKER_TEST_BROWSER_NATIVE", "").split(","):
        pytest.skip(f"opt in with DRY_WORKER_TEST_BROWSER_NATIVE={backend}")
    executable = os.environ.get(
        f"DRY_WORKER_TEST_BROWSER_{backend.upper()}"
    ) or shutil.which(backend, path=HOST_PATH)
    assert executable
    executable = Path(executable).resolve()
    fixture_cli = fixture_env / "bin" / backend
    fixture_cli.unlink(missing_ok=True)
    fixture_cli.symlink_to(executable)
    monkeypatch.setenv("DRY_WORKER_BACKENDS", backend)
    project = checkout(fixture_env, "login")
    page = project / "index.html"
    invocations = []
    before = '    document.querySelector("#result").textContent = "Login broken";'
    after = before.replace("broken", "ready")
    edit = {
        "codex": (
            "apply_patch",
            f"*** Begin Patch\n*** Update File: {page}\n@@\n-{before}\n+{after}\n*** End Patch\n",
        ),
        "claude": (
            "Edit",
            {"file_path": str(page), "old_string": before, "new_string": after},
        ),
        "agy": (
            "write_file",
            {
                "Path": str(page),
                "Content": page.read_text().replace(before, after),
                "Overwrite": True,
            },
        ),
    }[backend]

    class LoginModel(NativeModel):
        def reply(self, request):
            if self.step == 0:
                (launcher,) = (host_profile / "browser").glob("channel-*/request.sh")
                command = shlex.join(("/bin/sh", str(launcher)))
                assert command in json.dumps(request)
                invocations.append(command)
                self.actions = (
                    [shell(backend, command), edit, shell(backend, command)]
                    if self.round == 1
                    else [
                        *(
                            [shell(backend, invocations[0])]
                            if backend == "codex"
                            else []
                        ),
                        shell(backend, command),
                    ]
                )
            return super().reply(request)

    model = LoginModel(backend)
    runner = Runner(
        Settings(workspace_root=fixture_env / "workspaces"), BACKENDS, "fixture"
    )
    request = StartRequest(
        backend=backend,
        model="claude-sonnet-5-5" if backend == "claude" else None,
        task="Drydock browser native probe. Fix the broken browser test.",
        browser=True,
        web=True,
        workspace_access=WorkspaceAccess(
            worktree=str(project), test_argv=["node", "login.cjs"]
        ),
    )
    with ThreadingHTTPServer(("127.0.0.1", 0), model.handler()) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            configure_profile(
                backend,
                host_profile / backend,
                f"http://127.0.0.1:{server.server_port}",
                monkeypatch,
            )
            model.next_round([])
            async with asyncio.timeout(45):
                started = await runner.run(request)
                assert started.status == "completed", started.model_dump_json()
                assert started.session_id and started.workspace
                model.next_round([])
                resumed = await runner.run(
                    ResumeRequest(
                        **request.model_dump(),
                        session_id=started.session_id,
                        workspace=started.workspace,
                    )
                )
            assert resumed.status == "completed", resumed.model_dump_json()
        finally:
            await runner.shutdown()
            server.shutdown()
            thread.join()
    assert len(set(invocations)) == 2
    assert started.session_id == resumed.session_id
    assert started.workspace == resumed.workspace
    if backend == "codex":
        assert "No such file or directory" in json.dumps(model.observed)
    for result, codes in ((started, [1, 0]), (resumed, [0])):
        assert (
            result.structured_response
            and result.structured_response.model_dump() == ANSWER
        )
        assert result.browser_test and result.browser_test.status == "passed"
        assert result.permissions and result.permissions["browser"] and result.web
        assert [attempt.exit_code for attempt in result.browser_test.attempts] == codes
        for attempt in result.browser_test.attempts:
            assert attempt.log_path
            login = "Login broken" if attempt.exit_code else "Login ready"
            assert f"LOGIN={login}" in Path(attempt.log_path).read_text()
            read_trace(attempt.artifacts[0])
    assert not list((host_profile / "browser").glob("channel-*"))
