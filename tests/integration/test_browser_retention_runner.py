"""Integration tests for TASK-004 runner, CLI, and MCP retention coordination."""

from __future__ import annotations

import asyncio
import shutil
import sys
import threading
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
RETENTION_FIXTURES = FIXTURES / "retention"
SESSION_ID = "7bd743e7-c4a3-425c-9d0d-87cf5f6737a0"


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Set up an isolated profile (disjoint from /tmp), worktree, and fake claude binary."""
    executables = tmp_path / "bin"
    executables.mkdir()
    (executables / "python3").symlink_to(sys.executable)
    claude = executables / "claude"
    shutil.copyfile(RETENTION_FIXTURES / "worker.py", claude)
    claude.chmod(0o700)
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
        monkeypatch.setenv("RETENTION_BROWSER_ROOT", str(account / "browser"))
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
            test_argv=["/bin/echo", "ok"],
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


async def test_background_exception_preserves_worker_result_and_output(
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
        test_argv=["/bin/echo", "ok"],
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
