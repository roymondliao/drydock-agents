"""Exercise host test commands through the real round launcher."""

import asyncio
import json
import os
import shlex
import signal
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from drydock_agents.core import execution, profiles
from drydock_agents.core.browser import BrowserRound, host
from drydock_agents.core.errors import WorkerError
from drydock_agents.core.schemas import WorkspaceAccess

pytestmark = pytest.mark.asyncio


@pytest.fixture
def project(tmp_path, monkeypatch):
    worktree = tmp_path / "checkout with spaces"
    worktree.mkdir()
    with TemporaryDirectory(prefix=".browser-host-", dir=Path.cwd()) as directory:
        account = Path(directory).resolve() / "account"
        monkeypatch.setattr(profiles, "profile_root", lambda: account)
        monkeypatch.setattr(execution, "TERMINATION_GRACE", 0.2)
        yield worktree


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
    await until(path.is_file)
    return path.read_bytes()


async def until(condition):
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.025)


async def launch(binding, *args):
    proc = await asyncio.create_subprocess_exec(
        "/bin/sh",
        str(binding.launcher),
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(15):
            stdout, stderr = await proc.communicate()
        return proc.returncode, stdout, stderr
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


@pytest.mark.parametrize("command", ("project-test", "./tools/project-test"))
async def test_host_round_uses_live_worktree_and_argv(project, monkeypatch, command):
    tools = project / "tools"
    tools.mkdir()
    executable = tools / "project-test"
    executable.write_text(
        f'#!/bin/sh\nexec {shlex.quote(sys.executable)} ./test-project.py "$@"\n'
    )
    executable.chmod(0o700)
    (project / "current").write_text("broken")
    (project / "dependency").symlink_to(project / "current")
    (project / "test-project.py").write_text(
        """
import os, sys
from pathlib import Path

assert Path.cwd() == Path(os.environ["HOST_FIXTURE_WORKTREE"])
assert sys.argv[1:] == ["a b", "", "*"]
assert sys.stdin.read() == ""
current = Path("dependency").read_text()
Path("used-host").write_text(current)
artifacts = Path(os.environ["DRY_WORKER_BROWSER_ARTIFACTS"])
(artifacts / "report.txt").write_text(current)
(artifacts / "link").symlink_to(Path.cwd() / "dependency")
print("x" * 10000, flush=True)
print(current, file=sys.stderr, flush=True)
sys.exit(current == "broken")
"""
    )
    monkeypatch.setenv("PATH", os.pathsep.join(("tools", os.defpath)))
    monkeypatch.setenv("HOST_FIXTURE_WORKTREE", str(project))
    turn = browser_round(project, command, "a b", "", "*")
    async with turn:
        binding = turn.binding
        first = await launch(binding)
        assert first[0] == 1 and first[1].endswith(b"broken\n")
        assert first[1].startswith(b"[output truncated]\n")
        (project / "current").write_text("ready")
        assert (await launch(binding))[0] == 0
        assert (project / "used-host").read_text() == "ready"
    assert not binding.launcher.exists()
    assert (await launch(binding))[0] != 0
    assert [attempt.exit_code for attempt in turn.result().attempts] == [1, 0]
    for attempt, expected in zip(
        turn.result().attempts, ("broken", "ready"), strict=True
    ):
        assert attempt.log_path and Path(attempt.log_path).stat().st_size > 10_000
        assert [Path(path).read_text() for path in attempt.artifacts] == [expected]


async def test_browser_channel_rejects_invalid_requests_and_deduplicates(project):
    (project / "test.py").write_text(
        """
from pathlib import Path
import time
with Path("runs").open("a") as log:
    log.write("run\\n")
while not Path("release").exists():
    time.sleep(0.02)
"""
    )
    a = browser_round(project, sys.executable, "test.py")
    peer = browser_round(project, "/usr/bin/true")
    async with a, peer:
        binding = a.binding
        assert (await launch(binding, "extra"))[0] == 64
        assert not list(peer.binding.inbox.iterdir())
        for name, payload in (
            ("invalidArgv00001", {"argv": ["other"]}),
            ("idMismatch000001", {"id": "otherRequest0001"}),
            ("oversizedReq0001", {"extra": "x" * 2048}),
        ):
            submit(binding, name, **payload)
            assert (await reply(binding, name)).startswith(b"64\n")
        (binding.inbox / "linkedRequest001.json").symlink_to(project / "test.py")
        assert (await reply(binding, "linkedRequest001")).startswith(b"64\n")
        os.mkfifo(binding.inbox / "fifoRequest00001.json")
        assert (await reply(binding, "fifoRequest00001")).startswith(b"64\n")
        assert not (project / "runs").exists()
        submit(binding, "sameRequest00001")
        await until((project / "runs").exists)
        submit(binding, "sameRequest00001")
        submit(binding, "busyRequest00001")
        assert (await reply(binding, "busyRequest00001")).startswith(b"75\n")
        assert not (binding.replies / "sameRequest00001").exists()
        (project / "release").touch()
        assert (await reply(binding, "sameRequest00001")) == b"0\n"
        submit(binding, "sameRequest00001")
        await until(lambda: not (binding.inbox / "sameRequest00001.json").exists())
        assert (await reply(binding, "sameRequest00001")) == b"0\n"
        assert (project / "runs").read_text() == "run\n"
        assert peer.result().status == "not_run"


async def test_signal_has_same_status_in_launcher_and_result(project):
    turn = browser_round(
        project,
        sys.executable,
        "-c",
        "import os, signal; os.kill(os.getpid(), signal.SIGTERM)",
    )
    async with turn:
        assert (await launch(turn.binding))[0] == 128 + signal.SIGTERM
    (attempt,) = json.loads(turn.result().model_dump_json())["attempts"]
    assert attempt["status"] == "failed"
    assert attempt["exit_code"] == 128 + signal.SIGTERM


@pytest.mark.parametrize(
    "condition", ("missing-command", "missing-worktree", "overlap")
)
async def test_prepare_rejects_unavailable_host_scope(project, condition):
    path = project / "missing" if condition == "missing-worktree" else project
    argv = "./missing" if condition == "missing-command" else "/usr/bin/true"
    roots = (profiles.profile_root().parent,) if condition == "overlap" else ()
    turn = browser_round(path, argv, writable_roots=roots)
    with pytest.raises(WorkerError) as error:
        async with turn:
            pytest.fail("Prepared an unavailable scope")
    assert error.value.error.code == "browser_runtime_unavailable"
    assert turn.result().status == "not_run"


def live(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.mark.parametrize("end", ("normal", "cancel", "timeout", "startup"))
async def test_host_group_cleanup_keeps_peer_and_host_service(
    project, monkeypatch, end
):
    if end == "startup":
        spawned = asyncio.Event()
        release_handle = asyncio.Event()
        spawn = host.asyncio.create_subprocess_exec

        async def intercept(*args, **kwargs):
            process = await spawn(*args, **kwargs)
            if len(args) > 1 and args[1] == "parent.py":
                spawned.set()
                await release_handle.wait()
            return process

        monkeypatch.setattr(host.asyncio, "create_subprocess_exec", intercept)

    peer_ready = asyncio.Event()
    release_peer = asyncio.Event()

    async def respond(reader, writer):
        await reader.readline()
        peer_ready.set()
        await release_peer.wait()
        writer.write(b"response from independent host service\n")
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    async with await asyncio.start_server(respond, "127.0.0.1", 0) as service:
        port = service.sockets[0].getsockname()[1]
        (project / "parent.py").write_text(
            '''
import subprocess, sys, time
from pathlib import Path
child = subprocess.Popen([sys.executable, "-c", """
import os, signal, time
from pathlib import Path
signal.signal(signal.SIGTERM, signal.SIG_IGN)
Path("child.pid").write_text(str(os.getpid()))
time.sleep(120)
"""])
while not Path("child.pid").exists():
    time.sleep(0.02)
print("started", flush=True)
if sys.argv[1] == "normal":
    while not Path("exit-normally").exists():
        time.sleep(0.02)
else:
    time.sleep(120)
'''
        )
        deadline = asyncio.get_running_loop().time() + 3 if end == "timeout" else None
        turn = browser_round(
            project, sys.executable, "parent.py", end, deadline=deadline
        )
        ready = asyncio.Event()

        async def dispatch():
            async with asyncio.timeout_at(deadline), turn:
                binding = turn.binding
                submit(binding, "processGroup0001")
                ready.set()
                if end == "normal":
                    assert (await reply(binding, "processGroup0001")).startswith(b"0\n")
                else:
                    await asyncio.Future()

        async def check_cleanup(task):
            await ready.wait()
            binding = turn.binding
            child_file = project / "child.pid"
            await until(lambda: child_file.exists() and bool(child_file.read_text()))
            await until(
                lambda: any(
                    "started" in log.read_text()
                    for log in binding.launcher.parent.parent.glob(
                        "results/*/attempt-1/output.log"
                    )
                )
            )
            pid = int(child_file.read_text())
            if end == "startup":
                assert spawned.is_set()
            if end in ("cancel", "startup"):
                task.cancel()
                await until(lambda: not binding.launcher.exists())
                if end == "startup":
                    assert not task.done()
                    release_handle.set()
                with pytest.raises(asyncio.CancelledError):
                    await task
            elif end == "timeout":
                with pytest.raises(TimeoutError):
                    await task
            else:
                (project / "exit-normally").touch()
                await task
            await until(lambda: not live(pid))
            (attempt,) = turn.result().attempts
            assert attempt.status == {"normal": "passed", "timeout": "timed_out"}.get(
                end, "cancelled"
            )
            assert attempt.exit_code == (0 if end == "normal" else None)
            assert attempt.log_path and "started" in Path(attempt.log_path).read_text()
            assert not binding.inbox.parent.exists()
            assert turn.cleanup_error is None

        task = asyncio.create_task(dispatch())
        command = (
            f"import socket; s=socket.create_connection(('127.0.0.1', {port})); "
            "s.sendall(b'get\\n'); print(s.recv(1024).decode())"
        )
        async with browser_round(project, sys.executable, "-c", command) as peer:
            peer_task = asyncio.create_task(launch(peer.binding))
            try:
                async with asyncio.timeout(5):
                    await peer_ready.wait()
                await check_cleanup(task)
                assert not peer_task.done()
                release_peer.set()
                result = await peer_task
                assert result[0] == 0 and b"independent host service" in result[1]
            finally:
                release_peer.set()
                if end == "startup":
                    release_handle.set()
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, peer_task, return_exceptions=True)
