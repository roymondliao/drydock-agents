"""Integration tests for TASK-004 runner, CLI, and MCP retention coordination."""

from __future__ import annotations

import asyncio
import json
import shlex
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from fastmcp import Client

from drydock_agents.adapters import BACKENDS
from drydock_agents.core import profiles
from drydock_agents.core.browser.retention import (
    RetentionCoordinator,
    RetentionScanSession,
)
from drydock_agents.core.runner import Runner
from drydock_agents.core.schemas import (
    ResumeRequest,
    StartRequest,
    Status,
    WorkspaceAccess,
)
from drydock_agents.core.settings import Settings
from drydock_agents.interfaces.mcp_server import make_server

pytestmark = pytest.mark.asyncio

FIXTURES = Path(__file__).parents[1] / "fixtures"
SESSION_ID = "7bd743e7-c4a3-425c-9d0d-87cf5f6737a0"

_CLI_RETENTION_DRIVER = """
import os
import sys
import time
from pathlib import Path

from drydock_agents.core import profiles
from drydock_agents.core.browser.retention import RetentionScanSession
from drydock_agents.interfaces import cli

account = Path(sys.argv[1])
mode = sys.argv[2]
state_dir = Path(sys.argv[3])
cli_args = sys.argv[4:]

profiles.profile_root = lambda: account
profiles.account_home = lambda: account.parent

if mode == "pause":
    batch_calls = [0]

    def paused_step(self):
        batch_calls[0] += 1
        num = batch_calls[0]
        (state_dir / f"batch-{num}-started").touch()
        deadline = time.monotonic() + 15
        while not (state_dir / "release").exists() and time.monotonic() < deadline:
            if self._stop_event.is_set() and not (state_dir / "stop-seen").exists():
                (state_dir / "stop-seen").touch()
            time.sleep(0.01)
        (state_dir / f"batch-{num}-stop-flag").write_text(
            "1" if self._stop_event.is_set() else "0"
        )
        return not self._stop_event.is_set()

    real_close = RetentionScanSession.close

    def tracked_close(self):
        try:
            real_close(self)
        finally:
            (state_dir / "session-closed").touch()

    RetentionScanSession.step_batch = paused_step
    RetentionScanSession.close = tracked_close
elif mode == "explode":
    def exploding_step(self):
        (state_dir / "exploded").touch()
        raise RuntimeError("simulated retention crash")

    RetentionScanSession.step_batch = exploding_step
elif mode == "sigterm_stop":
    def track_step(self):
        (state_dir / "scan-started").touch()
        deadline = time.monotonic() + 15
        while not self._stop_event.is_set() and time.monotonic() < deadline:
            time.sleep(0.01)
        (state_dir / "scan-stopped").write_text(
            "1" if self._stop_event.is_set() else "0"
        )
        return False

    RetentionScanSession.step_batch = track_step

sys.argv = ["dry-worker", *cli_args]
cli.main()
"""


def _make_browser_prompt_worker(executables: Path) -> None:
    """Create a fake claude executable that executes the browser launcher command in prompt."""
    script = executables / "claude_browser.py"
    script.write_text(
        f"""
import json, re, shlex, subprocess, sys
raw = sys.stdin.read()
try:
    prompt = json.loads(raw).get("task", raw)
except ValueError:
    prompt = raw
match = re.search(r"(/bin/sh\\s+\\S+request\\.sh)", prompt)
if match is not None:
    res = subprocess.run(shlex.split(match.group(1)), capture_output=True)
    if res.returncode != 0:
        sys.exit(res.returncode)
payload = {{
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "permission_denials": [],
    "session_id": "{SESSION_ID}",
    "result": "browser ok",
    "structured_output": {{"answer": "browser ok", "artifacts": []}},
}}
print(json.dumps(payload), flush=True)
""",
        encoding="utf-8",
    )
    claude = executables / "claude"
    claude.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "--version" ]; then echo "2.1.332 (Fixture)"; exit 0; fi\n'
        f'exec {shlex.quote(sys.executable)} {shlex.quote(str(script))} "$@"\n',
        encoding="utf-8",
    )
    claude.chmod(0o700)


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Set up an isolated profile (disjoint from /tmp), worktree, and fake claude binary."""
    executables = tmp_path / "bin"
    executables.mkdir()
    _make_browser_prompt_worker(executables)
    settings_path = tmp_path / "settings.toml"
    settings_path.write_text(
        '[backends.claude]\nmodel = "claude-sonnet-4-6"\neffort = "medium"\n',
        encoding="utf-8",
    )
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    workspaces = tmp_path / "workspaces"

    monkeypatch.setenv("DRY_WORKER_CONFIG", str(settings_path))
    monkeypatch.setenv("DRY_WORKER_WORKSPACE_ROOT", str(workspaces))
    monkeypatch.setenv("PATH", str(executables))
    monkeypatch.delenv("DRY_WORKER_DEPTH", raising=False)
    monkeypatch.setenv("DRY_WORKER_BACKENDS", "claude")

    with TemporaryDirectory(prefix=".browser-t004-", dir=Path.cwd()) as host_dir:
        account = Path(host_dir).resolve() / "account"
        account.mkdir(mode=0o700)
        (account / "claude").mkdir(mode=0o700)
        monkeypatch.setattr(profiles, "profile_root", lambda: account)
        monkeypatch.setattr(profiles, "account_home", lambda: account.parent)
        yield {
            "tmp": tmp_path,
            "account": account,
            "browser_root": account / "browser",
            "worktree": worktree,
            "workspaces": workspaces,
            "executables": executables,
            "settings_path": settings_path,
        }


def _make_runner(
    env: dict[str, Path], *, host: str = "mcp", max_workers: int = 1
) -> Runner:
    settings = Settings(workspace_root=env["workspaces"], max_workers=max_workers)
    return Runner(settings, BACKENDS, host=host)


def _wait_file(path: Path, *, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return
        time.sleep(0.01)
    raise AssertionError(f"Timed out waiting for {path}")


async def test_scheduling_triggers_only_on_successful_browser_start_or_resume_and_coalesces(
    isolated_env: dict[str, Path],
):
    scheduled: list[Path] = []
    batch_entered = threading.Event()
    release_batch = threading.Event()
    session_creations = 0

    class FakeSession:
        def __init__(self, root: Path, stop_event: threading.Event) -> None:
            nonlocal session_creations
            session_creations += 1
            scheduled.append(root)
            self._stop = stop_event
            self.closed = False

        def step_batch(self) -> bool:
            batch_entered.set()
            release_batch.wait(timeout=10)
            return False

        def close(self) -> None:
            self.closed = True

    runner = _make_runner(isolated_env, host="mcp", max_workers=2)
    runner._retention = RetentionCoordinator(session_factory=FakeSession)

    try:
        # 1. Starting MCP server lifespan alone triggers NO scan.
        server = make_server(runner)
        async with Client(server):
            assert scheduled == []
        # Reset coordinator since lifespan shutdown stopped it.
        runner.closing = False
        runner._retention = RetentionCoordinator(session_factory=FakeSession)

        # 2. Non-browser start triggers NO scan.
        plain = await runner.run(StartRequest(task="hello", backend="claude"))
        assert plain.status == Status.COMPLETED
        assert scheduled == []

        # 3. Browser start that fails preparation (missing executable) triggers NO scan.
        bad_browser = await runner.run(
            StartRequest(
                task="check",
                backend="claude",
                browser=True,
                workspace_access=WorkspaceAccess(
                    worktree=str(isolated_env["worktree"]),
                    test_argv=["./does-not-exist"],
                ),
            )
        )
        assert bad_browser.status == Status.FAILED
        assert bad_browser.error is not None
        assert bad_browser.error.code == "browser_runtime_unavailable"
        assert scheduled == []

        # 4. Successful browser start schedules 1 scan task, NOT counted in runner._active.
        ok_access = WorkspaceAccess(
            worktree=str(isolated_env["worktree"]),
            test_argv=[sys.executable, "-c", "print('ok')"],
        )
        started = await runner.run(
            StartRequest(
                task="run browser",
                backend="claude",
                browser=True,
                workspace_access=ok_access,
            )
        )
        assert started.status == Status.COMPLETED
        assert len(runner._active) == 0
        await asyncio.to_thread(batch_entered.wait, 5)
        assert scheduled == [isolated_env["browser_root"]]
        assert len(runner._retention.active_roots()) == 1

        # 5. Overlapping browser resume for the same root coalesces onto the active task (no pile-up).
        assert started.workspace is not None
        resumed = await runner.run(
            ResumeRequest(
                task="follow up",
                backend="claude",
                session_id=SESSION_ID,
                workspace=started.workspace,
                browser=True,
                workspace_access=ok_access,
            )
        )
        assert resumed.status == Status.COMPLETED
        assert session_creations == 1
        assert len(runner._retention.active_roots()) == 1

        # Release batch and let scan finish cleanly; next browser call schedules a fresh scan.
        release_batch.set()
        for task in tuple(runner._retention._tasks.values()):
            await task
        assert runner._retention.active_roots() == ()

        resumed2 = await runner.run(
            ResumeRequest(
                task="follow up 2",
                backend="claude",
                session_id=SESSION_ID,
                workspace=started.workspace,
                browser=True,
                workspace_access=ok_access,
            )
        )
        assert resumed2.status == Status.COMPLETED
        assert session_creations == 2
    finally:
        release_batch.set()
        await runner.shutdown()


async def test_mcp_returns_while_scan_paused_and_shutdown_drains_without_extra_batches(
    isolated_env: dict[str, Path],
):
    batch_entered = threading.Event()
    release_batch = threading.Event()
    batches_run = 0
    closed = False
    stop_observed = False

    class PausedSession:
        def __init__(self, root: Path, stop_event: threading.Event) -> None:
            self._stop = stop_event

        def step_batch(self) -> bool:
            nonlocal batches_run, stop_observed
            batches_run += 1
            batch_entered.set()
            release_batch.wait(timeout=10)
            stop_observed = self._stop.is_set()
            return not self._stop.is_set()

        def close(self) -> None:
            nonlocal closed
            closed = True

    runner = _make_runner(isolated_env, host="mcp", max_workers=1)
    runner._retention = RetentionCoordinator(session_factory=PausedSession)

    ok_access = WorkspaceAccess(
        worktree=str(isolated_env["worktree"]),
        test_argv=[sys.executable, "-c", "print('mcp-ok')"],
    )
    try:
        # Run a browser round while scan is paused in batch 1: result returns WITHOUT waiting for scan!
        result = await runner.run(
            StartRequest(
                task="mcp browser",
                backend="claude",
                browser=True,
                workspace_access=ok_access,
            )
        )
        assert result.status == Status.COMPLETED
        assert result.response == "browser ok"
        await asyncio.to_thread(batch_entered.wait, 5)
        assert batches_run == 1
        assert not closed
        assert len(runner._retention.active_roots()) == 1

        # Initiate MCP shutdown: stop_event is set immediately, waits for in-flight batch, then closes.
        shutdown_task = asyncio.create_task(runner.shutdown())
        await asyncio.sleep(0.05)
        assert not shutdown_task.done()
        assert not closed

        release_batch.set()
        await asyncio.wait_for(shutdown_task, timeout=5)
        assert stop_observed is True
        assert batches_run == 1  # No second batch submitted after stop!
        assert closed is True
        assert runner._retention.active_roots() == ()
    finally:
        release_batch.set()
        await runner.shutdown()


async def test_cli_waits_for_inflight_batch_stops_new_batches_and_exits_cleanly(
    isolated_env: dict[str, Path],
):
    state_dir = isolated_env["tmp"] / "cli-pause-state"
    state_dir.mkdir()
    test_argv = json.dumps([sys.executable, "-c", "print('cli-ok')"])
    cmd = [
        sys.executable,
        "-c",
        _CLI_RETENTION_DRIVER,
        str(isolated_env["account"]),
        "pause",
        str(state_dir),
        "start",
        "--backend",
        "claude",
        "--browser",
        "--json",
        "--worktree",
        str(isolated_env["worktree"]),
        "--test-argv-json",
        test_argv,
    ]
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        assert proc.stdin is not None
        proc.stdin.write(b"run cli browser test")
        proc.stdin.close()

        # Wait until batch 1 is paused AND CLI's dispatch finally has called stop_retention().
        await asyncio.to_thread(_wait_file, state_dir / "batch-1-started")
        await asyncio.to_thread(_wait_file, state_dir / "stop-seen")
        assert proc.poll() is None
        assert not (state_dir / "session-closed").exists()

        # Unblock batch 1: no batch 2 runs, session closes, and CLI returns EOF + clean JSON + exit 0!
        (state_dir / "release").touch()
        stdout, stderr = await asyncio.to_thread(proc.communicate, None, 15)
        assert proc.returncode == 0, stderr
        assert stderr == b""
        payload = json.loads(stdout)
        assert payload["status"] == "completed"
        assert payload["response"]["answer"] == "browser ok"
        assert payload["browser_test"]["status"] == "passed"
        assert (state_dir / "batch-1-stop-flag").read_text() == "1"
        assert (state_dir / "session-closed").exists()
        assert not (state_dir / "batch-2-started").exists()
    finally:
        (state_dir / "release").touch()
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


async def test_cli_sigterm_during_stop_drains_resources_and_exits_143(
    isolated_env: dict[str, Path],
):
    state_dir = isolated_env["tmp"] / "cli-sigterm-during-stop"
    state_dir.mkdir()
    test_argv = json.dumps([sys.executable, "-c", "print('cli-ok')"])
    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            _CLI_RETENTION_DRIVER,
            str(isolated_env["account"]),
            "pause",
            str(state_dir),
            "start",
            "--backend",
            "claude",
            "--browser",
            "--json",
            "--worktree",
            str(isolated_env["worktree"]),
            "--test-argv-json",
            test_argv,
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        assert proc.stdin is not None
        proc.stdin.write(b"run cli browser test")
        proc.stdin.close()

        # Wait until worker finished and CLI is blocked INSIDE dispatch finally's stop_retention().
        await asyncio.to_thread(_wait_file, state_dir / "stop-seen")
        assert proc.poll() is None
        assert not (state_dir / "session-closed").exists()

        # Deliver SIGTERM during stop_retention(): must shield in-flight batch until release,
        # close session resources, and then exit 143 (128 + SIGTERM) instead of 0!
        proc.send_signal(signal.SIGTERM)
        await asyncio.sleep(0.05)
        assert proc.poll() is None
        assert not (state_dir / "session-closed").exists()

        (state_dir / "release").touch()
        stdout, stderr = await asyncio.to_thread(proc.communicate, None, 15)
        assert proc.returncode == 128 + signal.SIGTERM, stderr
        assert stdout == b""
        assert stderr == b""
        assert (state_dir / "session-closed").exists()
        assert not (state_dir / "batch-2-started").exists()
    finally:
        (state_dir / "release").touch()
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


async def test_cli_sigterm_stops_retention_before_exit(isolated_env: dict[str, Path]):
    # Use a slow worker so SIGTERM arrives while the browser round and retention scan are active.
    slow_claude = isolated_env["executables"] / "claude"
    ready_file = isolated_env["tmp"] / "worker-ready"
    slow_script = isolated_env["tmp"] / "slow_worker.py"
    slow_script.write_text(
        "import sys, time\n"
        "from pathlib import Path\n"
        'if sys.argv[1:] == ["--version"]:\n'
        '    print("2.1.332 (Fixture)")\n'
        "    sys.exit(0)\n"
        f"Path({str(ready_file)!r}).touch()\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )
    slow_claude.write_text(
        f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(slow_script))} "$@"\n',
        encoding="utf-8",
    )
    slow_claude.chmod(0o700)

    state_dir = isolated_env["tmp"] / "cli-sigterm-state"
    state_dir.mkdir()
    test_argv = json.dumps([sys.executable, "-c", "print('ok')"])
    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            _CLI_RETENTION_DRIVER,
            str(isolated_env["account"]),
            "sigterm_stop",
            str(state_dir),
            "start",
            "--backend",
            "claude",
            "--browser",
            "--json",
            "--worktree",
            str(isolated_env["worktree"]),
            "--test-argv-json",
            test_argv,
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        assert proc.stdin is not None
        proc.stdin.write(b"slow task")
        proc.stdin.close()

        await asyncio.to_thread(_wait_file, ready_file)
        await asyncio.to_thread(_wait_file, state_dir / "scan-started")

        proc.send_signal(signal.SIGTERM)
        stdout, stderr = await asyncio.to_thread(proc.communicate, None, 15)
        assert proc.returncode == 128 + signal.SIGTERM, stderr
        assert stdout == b""
        assert stderr == b""
        assert (state_dir / "scan-stopped").read_text() == "1"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


async def test_cancel_and_repeated_shutdown_never_close_while_thread_uses_fds(
    tmp_path: Path,
):
    entered = threading.Event()
    release = threading.Event()
    in_thread = False
    closed_while_in_thread = False
    close_count = 0

    class GuardedSession:
        def __init__(self, root: Path, stop_event: threading.Event) -> None:
            self._stop = stop_event

        def step_batch(self) -> bool:
            nonlocal in_thread
            in_thread = True
            entered.set()
            try:
                release.wait(timeout=10)
            finally:
                in_thread = False
            return True

        def close(self) -> None:
            nonlocal closed_while_in_thread, close_count
            if in_thread:
                closed_while_in_thread = True
            close_count += 1

    coord = RetentionCoordinator(session_factory=GuardedSession)
    task = coord.schedule(tmp_path / "browser")
    assert task is not None
    await asyncio.to_thread(entered.wait, 5)

    # Cancel the internal scan task AND call stop() from two callers:
    # - stop1 stays uncancelled (must complete normally despite internal task cancellation)
    # - stop2 gets externally cancelled (must still wait for teardown, then propagate CancelledError!)
    task.cancel()
    stop1 = asyncio.create_task(coord.stop())
    stop2 = asyncio.create_task(coord.stop())
    await asyncio.sleep(0.05)
    stop2.cancel()
    await asyncio.sleep(0.05)

    # Thread is still inside step_batch -> close() MUST NOT have run yet!
    assert in_thread is True
    assert close_count == 0
    assert not stop1.done() and not stop2.done()

    # Release thread: step_batch exits FIRST, THEN close() runs once;
    # stop1 returns normally while cancelled caller stop2 receives CancelledError.
    release.set()
    await asyncio.wait_for(stop1, timeout=5)
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(stop2, timeout=5)
    assert closed_while_in_thread is False
    assert close_count == 1

    # Repeated stop() after teardown is an immediate no-op, and schedule() stays forbidden.
    await coord.stop()
    assert coord.schedule(tmp_path / "browser") is None
    assert close_count == 1


async def test_cleanup_exception_is_completely_silent_across_runner_cli_and_mcp(
    isolated_env: dict[str, Path],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    # 1. In-process Runner + MCP server: exploding retention scan produces zero stdout/stderr/TaskResult noise.
    def explode_step(self) -> bool:
        raise RuntimeError("boom inside retention")

    monkeypatch.setattr(RetentionScanSession, "step_batch", explode_step)
    runner = _make_runner(isolated_env, host="mcp", max_workers=1)
    ok_access = WorkspaceAccess(
        worktree=str(isolated_env["worktree"]),
        test_argv=[sys.executable, "-c", "print('ok')"],
    )
    notifications: list[object] = []

    async def on_progress(_backend: str) -> None:
        notifications.append("backend_selected")

    result = await runner.run(
        StartRequest(
            task="silent check",
            backend="claude",
            browser=True,
            workspace_access=ok_access,
        ),
        on_backend_selected=on_progress,
    )
    await runner.shutdown()
    captured = capsys.readouterr()
    assert result.status == Status.COMPLETED
    assert result.error is None
    assert result.warnings == []
    assert notifications == ["backend_selected"]
    assert captured.out == ""
    assert captured.err == ""

    # 2. Subprocess CLI: exploding retention scan produces zero stderr and pure JSON stdout.
    state_dir = isolated_env["tmp"] / "cli-explode-state"
    state_dir.mkdir()
    test_argv = json.dumps([sys.executable, "-c", "print('cli-silent')"])
    completed = await asyncio.to_thread(
        subprocess.run,
        [
            sys.executable,
            "-c",
            _CLI_RETENTION_DRIVER,
            str(isolated_env["account"]),
            "explode",
            str(state_dir),
            "start",
            "--backend",
            "claude",
            "--browser",
            "--json",
            "--worktree",
            str(isolated_env["worktree"]),
            "--test-argv-json",
            test_argv,
        ],
        input=b"cli silent check",
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stderr == b""
    assert (state_dir / "exploded").exists()
    cli_payload = json.loads(completed.stdout)
    assert cli_payload["status"] == "completed"
    assert cli_payload["response"]["answer"] == "browser ok"
    assert "error" not in cli_payload or cli_payload["error"] is None
    assert cli_payload["warnings"] == []
