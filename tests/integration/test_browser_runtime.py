"""TASK-003 BrowserRound tests with a real shell channel and local Docker."""

import asyncio
import json
import os
import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import pytest

from drydock_agents.core import profiles
from drydock_agents.core.browser import BrowserRound
from drydock_agents.core.browser import docker, round as round_module
from drydock_agents.core.errors import WorkerError
from drydock_agents.core.schemas import WorkspaceAccess

FIXTURE = Path(__file__).parents[1] / "fixtures/browser_e2e"
IMAGE = os.environ.get("DRY_WORKER_TEST_BROWSER_IMAGE")
pytestmark = pytest.mark.asyncio
docker_required = pytest.mark.skipif(
    not IMAGE,
    reason="set DRY_WORKER_TEST_BROWSER_IMAGE to the loaded TASK-001 fixture image",
)


@pytest.fixture
def project(tmp_path, monkeypatch):
    worktree = tmp_path / "checkout with spaces"
    worktree.mkdir()
    for name in ("login.cjs", "index.html"):
        shutil.copyfile(FIXTURE / name, worktree / name)
    if IMAGE:
        monkeypatch.setenv("DRY_WORKER_BROWSER_IMAGE", IMAGE)
    else:
        monkeypatch.setenv("DRY_WORKER_BROWSER_IMAGE", "local-fixture:loaded")
    # Keep controls out of the pytest and native temporary roots.
    with TemporaryDirectory(prefix=".browser-runtime-", dir=Path.cwd()) as host:
        account = Path(host).resolve() / "account"
        monkeypatch.setattr(profiles, "profile_root", lambda: account)
        yield worktree, account


def browser_round(worktree, *argv, writable_roots=(), deadline=None):
    return BrowserRound(
        WorkspaceAccess(worktree=str(worktree), test_argv=list(argv)),
        private_workspace=worktree.parent / "private",
        writable_roots=writable_roots,
        deadline=deadline,
    )


def submit(binding, request_id, **extra):
    pending = binding.inbox / f".{request_id}"
    pending.write_text(json.dumps({"version": 1, "id": request_id} | extra))
    pending.replace(binding.inbox / f"{request_id}.json")


async def reply(binding, request_id):
    path = binding.replies / request_id
    async with asyncio.timeout(5):
        while not path.exists():
            await asyncio.sleep(0.02)
    return path.read_bytes()


async def launch(binding, *args):
    proc = await asyncio.create_subprocess_exec(
        "/bin/sh",
        str(binding.launcher),
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(30):
            stdout, stderr = await proc.communicate()
        return proc.returncode, stdout, stderr
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def test_browser_channel_rejects_invalid_requests_and_deduplicates(
    project, monkeypatch
):
    worktree, account = project
    secret = worktree.parent / "secret"
    secret.write_text("fixture host secret")
    started = asyncio.Event()
    release = asyncio.Event()
    accepted = []

    class GatedDriver:
        def __init__(self, *_):
            pass

        async def prepare(self, *_):
            pass

        async def run(self, name, snapshot, raw, argv, log):
            accepted.append(argv)
            assert (snapshot / "index.html").exists()
            assert not (snapshot / ".git").exists()
            assert not (snapshot / ".env").exists()
            started.set()
            await release.wait()
            log.write_bytes(b"log\n" * 5000)
            (raw / "trace.zip").write_bytes(b"test trace")
            (raw / "escape").symlink_to(secret)
            (raw / "outside-dir").symlink_to(secret.parent, target_is_directory=True)
            return 1

    monkeypatch.setattr(round_module, "DockerDriver", GatedDriver)
    (worktree / ".git").write_text("gitdir: outside")
    (worktree / ".env").write_text("fixture secret")
    access = WorkspaceAccess(
        worktree=str(worktree), test_argv=["node", "login.cjs", "a b", "", "*"]
    )
    scope = BrowserRound(access, private_workspace=worktree.parent / "private")
    assert access.test_argv is not None
    access.test_argv[:] = ["/bin/false"]
    async with scope:
        binding = scope.binding
        assert binding.launcher.is_relative_to(account)
        assert (await launch(binding, "/bin/false"))[0] == 64
        submit(binding, "invalidArgv00001", argv=["/bin/false"])
        assert (await reply(binding, "invalidArgv00001")).startswith(b"64\n")
        submit(binding, "idMismatch000001", id="otherRequest0001")
        assert (await reply(binding, "idMismatch000001")).startswith(b"64\n")
        submit(binding, "oversizedReq0001", extra="x" * 2048)
        assert (await reply(binding, "oversizedReq0001")).startswith(b"64\n")
        (binding.inbox / "linkedRequest001.json").symlink_to(secret)
        assert (await reply(binding, "linkedRequest001")).startswith(b"64\n")
        os.mkfifo(binding.inbox / "fifoRequest00001.json")
        assert (await reply(binding, "fifoRequest00001")).startswith(b"64\n")
        assert accepted == []
        submit(binding, "sameRequest00001")
        async with asyncio.timeout(5):
            await started.wait()
        submit(binding, "sameRequest00001")
        submit(binding, "busyRequest00001")
        assert (await reply(binding, "busyRequest00001")).startswith(b"75\n")
        assert not (binding.replies / "sameRequest00001").exists()
        release.set()
        first = await reply(binding, "sameRequest00001")
        assert first.startswith(b"1\n[output truncated]\n")
        assert len(first) < 8300
        submit(binding, "sameRequest00001")
        async with asyncio.timeout(5):
            while (binding.inbox / "sameRequest00001.json").exists():
                await asyncio.sleep(0.02)
        assert await reply(binding, "sameRequest00001") == first
        assert accepted == [("node", "login.cjs", "a b", "", "*")]

    assert not binding.launcher.exists()
    assert not binding.inbox.parent.exists()
    (attempt,) = scope.result().attempts
    assert attempt.exit_code == 1 and attempt.status == "failed"
    assert attempt.log_path and Path(attempt.log_path).read_bytes() == b"log\n" * 5000
    assert [Path(path).name for path in attempt.artifacts] == ["trace.zip"]
    assert secret.read_text() == "fixture host secret"


@pytest.mark.parametrize(
    "unsafe",
    (
        "worktree-link",
        "worktree-hardlink",
        "scope-overlap",
        "temporary-root",
        "host-root",
    ),
)
async def test_browser_rejects_host_path_boundaries(project, monkeypatch, unsafe):
    worktree, account = project

    class NoDocker:
        def __init__(self, *_):
            if unsafe not in ("worktree-link", "worktree-hardlink"):
                pytest.fail("The runtime reached Docker before rejecting host paths")

    monkeypatch.setattr(round_module, "DockerDriver", NoDocker)
    roots = ()
    if unsafe == "worktree-link":
        (worktree / "outside").symlink_to(worktree.parent)
    elif unsafe == "worktree-hardlink":
        outside = worktree.parent / "outside"
        outside.write_text("host fixture")
        os.link(outside, worktree / "outside")
    elif unsafe == "scope-overlap":
        roots = (account.parent,)
    elif unsafe == "temporary-root":
        monkeypatch.setattr(
            profiles, "profile_root", lambda: worktree.parent / "account"
        )
    else:
        worktree = profiles.account_home()
    scope = browser_round(worktree, "/bin/sh", writable_roots=roots)
    with pytest.raises(WorkerError) as error:
        async with scope:
            pytest.fail("Unsafe runtime was enabled")
    assert error.value.error.code == "browser_runtime_unavailable"
    assert scope.result().status == "not_run"


async def test_browser_deadline_finalizes_active_attempt(project, monkeypatch):
    worktree, _ = project
    running = asyncio.Event()

    class WaitingDriver:
        def __init__(self, *_):
            pass

        async def prepare(self, *_):
            pass

        async def run(self, name, snapshot, raw, argv, log):
            log.write_text("started\n")
            running.set()
            await asyncio.Future()

    monkeypatch.setattr(round_module, "DockerDriver", WaitingDriver)
    deadline = asyncio.get_running_loop().time() + 1
    scope = browser_round(worktree, "/bin/sh", deadline=deadline)
    with pytest.raises(TimeoutError):
        async with asyncio.timeout_at(deadline):
            async with scope:
                binding = scope.binding
                submit(binding, "deadline00000001")
                await running.wait()
                await asyncio.Future()
    (attempt,) = scope.result().attempts
    assert attempt.status == "timed_out" and attempt.exit_code is None
    assert attempt.log_path and Path(attempt.log_path).read_text() == "started\n"
    assert not binding.inbox.parent.exists()


@docker_required
async def test_browser_round_runs_chromium_twice_and_persists_logs(project):
    worktree, account = project
    # Exercise safe artifact collection with data actually made inside Docker.
    (worktree / "run.sh").write_text(
        'ln -s /etc/passwd "$DRY_WORKER_BROWSER_ARTIFACTS/escape"\n'
        "exec node login.cjs\n"
    )
    scope = browser_round(worktree, "/bin/sh", "run.sh")
    async with scope:
        binding = scope.binding
        first = await launch(binding)
        assert first[0] == 1 and b"LOGIN=Login broken" in first[1], first
        page = worktree / "index.html"
        page.write_text(page.read_text().replace("Login broken", "Login ready"))
        second = await launch(binding)
        assert second[0] == 0 and b"LOGIN=Login ready" in second[1], second
        ids = [path.name for path in binding.replies.iterdir()]
        assert len(ids) == 2 and all(
            re.fullmatch(r"[A-Za-z0-9]{16}", item) for item in ids
        )
        assert scope.result().status == "passed"

    assert not binding.inbox.parent.exists()
    attempts = scope.result().attempts
    assert [(attempt.number, attempt.exit_code) for attempt in attempts] == [
        (1, 1),
        (2, 0),
    ]
    for attempt, expected in zip(
        attempts, ("Login broken", "Login ready"), strict=True
    ):
        assert attempt.log_path is not None
        path = Path(attempt.log_path)
        assert path.is_relative_to(account)
        assert expected in path.read_text()
        assert len(attempt.artifacts) == 1
        with ZipFile(attempt.artifacts[0]) as trace:
            assert trace.testzip() is None
            assert any(name.endswith(".trace") for name in trace.namelist())
        print(
            f"attempt={attempt.number} exit={attempt.exit_code} log={path} trace={attempt.artifacts[0]}"
        )


@docker_required
@pytest.mark.parametrize("stage", ("create", "attach"))
async def test_browser_cancellation_removes_real_container_and_keeps_logs(
    project, monkeypatch, stage
):
    worktree, account = project
    ready = asyncio.Event()
    release = asyncio.Event()
    created = None
    attach_process = None
    docker_call = docker.DockerDriver._call
    spawn = asyncio.create_subprocess_exec

    async def intercept(self, *args):
        nonlocal created
        output = await docker_call(self, *args)
        if args[0] == "create" and args[2].endswith("-2"):
            assert output.returncode == 0
            created = (self, args[2])
            if stage == "create":
                ready.set()
                await release.wait()
        return output

    async def capture(*args, **kwargs):
        nonlocal attach_process
        result = await spawn(*args, **kwargs)
        if args[-3:-1] == ("start", "--attach") and args[-1].endswith("-2"):
            attach_process = result
            ready.set()
        return result

    monkeypatch.setattr(docker.DockerDriver, "_call", intercept)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", capture)
    (worktree / "wait.sh").write_text("echo task-completed\n")
    scope = browser_round(worktree, "/bin/sh", "wait.sh")
    binding = None
    launcher_task = None

    async def run():
        nonlocal binding, launcher_task
        async with scope:
            binding = scope.binding
            assert (await launch(binding))[0] == 0
            (worktree / "wait.sh").write_text("echo task-active\nexec sleep 120\n")
            launcher_task = asyncio.create_task(launch(binding))
            await asyncio.Future()

    dispatch = asyncio.create_task(run())
    logger = asyncio.create_task(ready.wait())
    try:
        async with asyncio.timeout(25):
            done, _ = await asyncio.wait(
                (dispatch, logger), return_when=asyncio.FIRST_COMPLETED
            )
            if dispatch in done:
                dispatch.result()
                pytest.fail("Browser round ended before the cancellation gate")
        assert created is not None
        driver, name = created
        present = await docker_call(driver, "container", "inspect", name)
        assert present.returncode == 0
        if stage == "attach":
            async with asyncio.timeout(5):
                while True:
                    state = await docker_call(
                        driver,
                        "container",
                        "inspect",
                        "--format",
                        "{{.State.Running}}",
                        name,
                    )
                    if state.stdout.strip() == b"true":
                        break
                    await asyncio.sleep(0.05)
        dispatch.cancel()
        if stage == "create":
            assert binding is not None
            async with asyncio.timeout(5):
                while binding.launcher.exists():
                    await asyncio.sleep(0.02)
            assert not dispatch.done(), "cleanup must settle in-flight Docker creation"
            assert (
                await docker_call(driver, "container", "inspect", name)
            ).returncode == 0
            dispatch.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await dispatch
        assert binding is not None and not binding.inbox.parent.exists()
        assert launcher_task is not None
        assert (await launcher_task)[0] == 125
        result = await spawn(
            *driver._cli,
            "container",
            "inspect",
            name,
            env=driver._env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, errors = await result.communicate()
        assert result.returncode == 1 and b"No such" in errors
        if stage == "attach":
            assert attach_process is not None and attach_process.returncode is not None
        first, second = scope.result().attempts
        assert first.log_path and "task-completed" in Path(first.log_path).read_text()
        assert second.status == "cancelled" and second.exit_code is None
        assert second.log_path and Path(second.log_path).is_file()
        assert not list((account / "browser").glob("staging-*"))
    finally:
        release.set()
        dispatch.cancel()
        logger.cancel()
        await asyncio.gather(dispatch, logger, return_exceptions=True)
        if launcher_task is not None:
            await launcher_task
