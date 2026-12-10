"""Integration tests for TASK-002 browser round and attempt lifecycle retention markers."""

from __future__ import annotations

import asyncio
import errno
import os
import signal
import stat
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from drydock_agents.core import execution, profiles
from drydock_agents.core.browser import BrowserRound, host, retention
from drydock_agents.core.browser import round as browser_round_mod
from drydock_agents.core.errors import WorkerError
from drydock_agents.core.schemas import WorkspaceAccess

pytestmark = pytest.mark.asyncio


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    # Profile root must be disjoint from system temp dirs per BrowserRound.check_disjoint.
    with TemporaryDirectory(prefix=".browser-retention-", dir=Path.cwd()) as directory:
        account = Path(directory).resolve() / "account"
        monkeypatch.setattr(profiles, "profile_root", lambda: account)
        monkeypatch.setattr(execution, "TERMINATION_GRACE", 0.2)
        yield worktree


def _make_round(
    worktree: Path, *argv: str, deadline: float | None = None
) -> BrowserRound:
    return BrowserRound(
        WorkspaceAccess(worktree=str(worktree), test_argv=list(argv)),
        private_workspace=worktree.parent / "private",
        deadline=deadline,
    )


async def _launch(binding) -> tuple[int, bytes, bytes]:
    proc = await asyncio.create_subprocess_exec(
        "/bin/sh",
        str(binding.launcher),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(15):
            stdout, stderr = await proc.communicate()
        assert proc.returncode is not None
        return proc.returncode, stdout, stderr
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def _until(predicate, *, timeout: float = 5.0) -> None:
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.02)


def _read_round_on_disk(
    browser_root: Path, round_id: str
) -> tuple[retention.RoundState | None, dict[int, retention.ProcessState | None]]:
    r_name = retention.round_dir_name(round_id)
    with (
        retention.closing_fd(retention.open_browser_root(browser_root)) as root_fd,
        retention.closing_fd(
            retention.open_private_dir(
                root_fd, retention.RESULTS_DIR_NAME, create=False
            )
        ) as results_fd,
        retention.closing_fd(
            retention.open_existing_dir(results_fd, r_name)
        ) as round_fd,
    ):
        r_state = retention.read_round_state(round_fd, expected_round_id=round_id)
        attempts: dict[int, retention.ProcessState | None] = {}
        for entry in os.listdir(round_fd):
            num = retention.parse_attempt_dir_name(entry)
            if num is not None:
                with retention.closing_fd(
                    retention.open_existing_dir(round_fd, entry)
                ) as attempt_fd:
                    attempts[num] = retention.read_process_state(attempt_fd)
        return r_state, attempts


def _can_acquire_round_lock(browser_root: Path, round_id: str) -> bool:
    r_name = retention.round_dir_name(round_id)
    with (
        retention.closing_fd(retention.open_browser_root(browser_root)) as root_fd,
        retention.closing_fd(
            retention.open_private_dir(
                root_fd, retention.RESULTS_DIR_NAME, create=False
            )
        ) as results_fd,
        retention.closing_fd(
            retention.open_existing_dir(results_fd, r_name)
        ) as round_fd,
    ):
        lock = retention.acquire_round_lock(round_fd)
        if lock is None:
            return False
        lock.release()
        return True


async def test_failed_then_passed_retry_publishes_markers_and_cleans_paired_channel(
    project: Path, monkeypatch: pytest.MonkeyPatch
):
    (project / "status.txt").write_text("fail")
    (project / "test.py").write_text(
        """
import os, sys
from pathlib import Path

mode = Path("status.txt").read_text().strip()
artifacts = Path(os.environ["DRY_WORKER_BROWSER_ARTIFACTS"])
(artifacts / "out.txt").write_text(mode)
print(f"attempt:{mode}", flush=True)
sys.exit(0 if mode == "pass" else 1)
"""
    )

    events: list[str] = []
    real_remove_channel = browser_round_mod._remove_channel
    real_mark_finished = retention.RoundHandle.mark_finished
    real_release = retention.RoundHandle.release

    def spy_remove_channel(channel: Path) -> None:
        events.append("remove_channel")
        real_remove_channel(channel)

    def spy_mark_finished(self, finished_at=None):
        events.append("mark_finished")
        assert not self.lock.closed
        return real_mark_finished(self, finished_at)

    def spy_release(self) -> None:
        events.append("release_lock")
        real_release(self)

    monkeypatch.setattr(browser_round_mod, "_remove_channel", spy_remove_channel)
    monkeypatch.setattr(retention.RoundHandle, "mark_finished", spy_mark_finished)
    monkeypatch.setattr(retention.RoundHandle, "release", spy_release)

    turn = _make_round(project, sys.executable, "test.py")
    async with turn:
        root = turn.browser_root
        assert root == (profiles.profile_root() / "browser").resolve()
        channel_dir = turn.binding.launcher.parent
        round_id = retention.parse_channel_dir_name(channel_dir.name)
        assert round_id is not None
        assert stat.S_IMODE(channel_dir.lstat().st_mode) == 0o700
        assert (
            root / retention.RESULTS_DIR_NAME / retention.round_dir_name(round_id)
        ).is_dir()

        # Round lock is held for the entire active round; finished_at is null while running.
        assert not _can_acquire_round_lock(root, round_id)
        active_state, _ = _read_round_on_disk(root, round_id)
        assert active_state == retention.RoundState(
            round_id=round_id, finished_at=None, abandoned_observed_at=None
        )

        # First attempt fails, second attempt succeeds.
        code1, out1, _ = await _launch(turn.binding)
        assert code1 == 1 and b"attempt:fail" in out1

        (project / "status.txt").write_text("pass")
        code2, out2, _ = await _launch(turn.binding)
        assert code2 == 0 and b"attempt:pass" in out2

    # Shutdown order: remove_channel -> mark_finished -> release_lock.
    assert events == ["remove_channel", "mark_finished", "release_lock"]
    assert not channel_dir.exists()
    assert turn.cleanup_error is None
    assert _can_acquire_round_lock(root, round_id)

    # Existing BrowserTestResult contract preserved.
    result = turn.result()
    assert result.status == "passed"
    assert [a.status for a in result.attempts] == ["failed", "passed"]
    assert [a.exit_code for a in result.attempts] == [1, 0]
    for attempt, expected in zip(result.attempts, ("fail", "pass"), strict=True):
        assert attempt.log_path and expected in Path(attempt.log_path).read_text()
        assert [Path(p).read_text() for p in attempt.artifacts] == [expected]

    final_state, attempts = _read_round_on_disk(root, round_id)
    assert final_state is not None
    assert final_state.round_id == round_id
    assert final_state.finished_at is not None
    assert final_state.abandoned_observed_at is None
    assert attempts == {
        1: retention.ProcessState(state="stopped"),
        2: retention.ProcessState(state="stopped"),
    }


async def test_launch_failure_without_group_records_stopped_and_finishes_round(
    project: Path, monkeypatch: pytest.MonkeyPatch
):
    real_exec = host.asyncio.create_subprocess_exec

    async def fail_spawn(*args, **kwargs):
        if kwargs.get("start_new_session"):
            raise FileNotFoundError("executable vanished before exec")
        return await real_exec(*args, **kwargs)

    monkeypatch.setattr(host.asyncio, "create_subprocess_exec", fail_spawn)

    turn = _make_round(project, sys.executable, "-c", "pass")
    async with turn:
        root = turn.browser_root
        round_id = retention.parse_channel_dir_name(turn.binding.launcher.parent.name)
        assert round_id is not None
        code, _, _ = await _launch(turn.binding)
        assert code == 125

    assert turn.cleanup_error is None
    assert turn.result().status == "error"
    final_state, attempts = _read_round_on_disk(root, round_id)
    assert final_state is not None and final_state.finished_at is not None
    assert attempts == {1: retention.ProcessState(state="stopped")}


async def test_interruption_before_launch_and_before_pgid_never_marks_stopped(
    project: Path, monkeypatch: pytest.MonkeyPatch
):
    # Stage 1: interrupt right after 'starting' is written, before subprocess exec.
    real_exec = host.asyncio.create_subprocess_exec
    stage_one_log = project / "stage1.log"
    stage_one_artifacts = project / "stage1-artifacts"
    stage_one_artifacts.mkdir()
    stage_one_states: list[retention.ProcessState] = []

    async def abort_before_launch(*_args, **_kwargs):
        raise RuntimeError("injected crash before launch")

    monkeypatch.setattr(host.asyncio, "create_subprocess_exec", abort_before_launch)
    with pytest.raises(RuntimeError, match="injected crash before launch"):
        await host.run_test(
            sys.executable,
            (sys.executable, "-c", "pass"),
            project,
            stage_one_log,
            stage_one_artifacts,
            record_state=stage_one_states.append,
        )
    assert stage_one_states == [retention.ProcessState(state="starting")]

    # Stage 2: cancel caller after subprocess spawns, before PGID is recorded;
    # disk must stay 'starting' while blocked, then record running(pgid) and
    # only record 'stopped' after reaping confirms group absence.
    spawned = asyncio.Event()
    release_handle = asyncio.Event()
    observed_states: list[retention.ProcessState] = []
    real_write_process = retention.write_process_state

    async def pause_after_spawn(*args, **kwargs):
        proc = await real_exec(*args, **kwargs)
        if kwargs.get("start_new_session"):
            spawned.set()
            await release_handle.wait()
        return proc

    def spy_write_process(attempt_fd: int, state: retention.ProcessState) -> None:
        observed_states.append(state)
        real_write_process(attempt_fd, state)

    monkeypatch.setattr(host.asyncio, "create_subprocess_exec", pause_after_spawn)
    monkeypatch.setattr(retention, "write_process_state", spy_write_process)

    turn = _make_round(project, sys.executable, "-c", "import time; time.sleep(60)")
    ready = asyncio.Event()

    async def run_round() -> None:
        async with turn:
            ready.set()
            await _launch(turn.binding)

    task = asyncio.create_task(run_round())
    try:
        await ready.wait()
        root = turn.browser_root
        round_id = retention.parse_channel_dir_name(turn.binding.launcher.parent.name)
        assert round_id is not None

        await spawned.wait()
        # Before PGID is recorded, on-disk state MUST be 'starting', never 'stopped'.
        state_mid, attempts_mid = _read_round_on_disk(root, round_id)
        assert state_mid is not None and state_mid.finished_at is None
        assert attempts_mid == {1: retention.ProcessState(state="starting")}

        # Cancel caller while launch handle is still paused; then release handle.
        task.cancel()
        await _until(
            lambda: not turn.binding.launcher.exists() if turn._binding else True
        )
        release_handle.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        release_handle.set()
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    # Launch task recorded running(pgid) even after caller cancellation, then stopped after reap.
    assert [s.state for s in observed_states] == ["starting", "running", "stopped"]
    assert observed_states[1].pgid is not None and observed_states[1].pgid > 0
    final_state, final_attempts = _read_round_on_disk(root, round_id)
    assert final_state is not None and final_state.finished_at is not None
    assert final_attempts == {1: retention.ProcessState(state="stopped")}


async def test_running_state_and_reap_failure_keep_running_without_finished_at(
    project: Path, monkeypatch: pytest.MonkeyPatch
):
    (project / "sleep.py").write_text(
        """
import os, time
from pathlib import Path
Path("pgid.txt").write_text(str(os.getpgrp()))
time.sleep(60)
"""
    )

    real_reap = host._reap_group
    captured_pgid: int | None = None

    async def fail_reap(process: asyncio.subprocess.Process) -> int:
        nonlocal captured_pgid
        captured_pgid = process.pid
        raise PermissionError("simulated reap failure")

    monkeypatch.setattr(host, "_reap_group", fail_reap)

    turn = _make_round(project, sys.executable, "sleep.py")
    ready = asyncio.Event()

    async def run_round() -> None:
        async with turn:
            ready.set()
            await _launch(turn.binding)

    task = asyncio.create_task(run_round())
    try:
        await ready.wait()
        root = turn.browser_root
        round_id = retention.parse_channel_dir_name(turn.binding.launcher.parent.name)
        assert round_id is not None

        pgid_file = project / "pgid.txt"
        await _until(lambda: pgid_file.exists() and bool(pgid_file.read_text()))
        live_pgid = int(pgid_file.read_text())

        # During running, on-disk process.json records running + positive PGID.
        state_running, attempts_running = _read_round_on_disk(root, round_id)
        assert state_running is not None and state_running.finished_at is None
        assert attempts_running == {
            1: retention.ProcessState(state="running", pgid=live_pgid)
        }

        # Cancel triggers reap, which fails with BrowserCleanupError while group is alive.
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        assert turn.cleanup_error is not None
        assert _can_acquire_round_lock(root, round_id)
        # On-disk state MUST remain running(pgid) and round.json MUST NOT have finished_at.
        state_after, attempts_after = _read_round_on_disk(root, round_id)
        assert state_after is not None and state_after.finished_at is None
        assert attempts_after == {
            1: retention.ProcessState(state="running", pgid=live_pgid)
        }
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        # Reap the leaked test group so no background process remains.
        if captured_pgid is not None:
            pgid = captured_pgid
            try:
                os.killpg(pgid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await _until(lambda: host._group_probe(pgid) is True)
        monkeypatch.setattr(host, "_reap_group", real_reap)


async def test_unconfirmed_group_absence_never_marks_stopped_or_finished(
    project: Path, monkeypatch: pytest.MonkeyPatch
):
    # Even when _reap_group succeeds, if signal-0 group probe gets EPERM,
    # host must NOT record stopped and round must NOT publish finished_at.
    monkeypatch.setattr(host, "_group_probe", lambda _pgid: None)

    turn = _make_round(project, sys.executable, "-c", "print('ok')")
    async with turn:
        root = turn.browser_root
        round_id = retention.parse_channel_dir_name(turn.binding.launcher.parent.name)
        assert round_id is not None
        code, out, _ = await _launch(turn.binding)
        assert code == 0 and b"ok" in out

    # Worker result and cleanup_error stay healthy, but stopped/finished_at are withheld.
    assert turn.cleanup_error is None
    assert turn.result().status == "passed"
    assert _can_acquire_round_lock(root, round_id)
    final_state, attempts = _read_round_on_disk(root, round_id)
    assert final_state is not None and final_state.finished_at is None
    assert attempts[1] is not None and attempts[1].state == "running"


async def test_metadata_write_failures_preserve_worker_contract_without_finished_at(
    project: Path, monkeypatch: pytest.MonkeyPatch
):
    # 1. process.json write failure: test still passes, cleanup_error is None, no finished_at.
    def fail_process_write(_attempt_fd: int, _state: retention.ProcessState) -> None:
        raise OSError(errno.ENOSPC, "simulated metadata disk full")

    monkeypatch.setattr(retention, "write_process_state", fail_process_write)
    turn = _make_round(project, sys.executable, "-c", "print('still-ok')")
    async with turn:
        root = turn.browser_root
        round_id = retention.parse_channel_dir_name(turn.binding.launcher.parent.name)
        assert round_id is not None
        code, out, _ = await _launch(turn.binding)
        assert code == 0 and b"still-ok" in out

    assert turn.cleanup_error is None
    assert turn.result().status == "passed"
    assert not (root / retention.channel_dir_name(round_id)).exists()
    assert _can_acquire_round_lock(root, round_id)
    final_state, attempts = _read_round_on_disk(root, round_id)
    assert final_state is not None and final_state.finished_at is None
    assert attempts == {1: None}

    # 2. mark_finished (round.json update on close) failure: worker result still clean.
    monkeypatch.undo()
    monkeypatch.setattr(profiles, "profile_root", lambda: root.parent)

    def fail_mark_finished(self, finished_at=None):
        raise OSError(errno.EIO, "simulated round.json write error")

    monkeypatch.setattr(retention.RoundHandle, "mark_finished", fail_mark_finished)
    turn2 = _make_round(project, sys.executable, "-c", "print('ok-2')")
    async with turn2:
        round_id_2 = retention.parse_channel_dir_name(
            turn2.binding.launcher.parent.name
        )
        assert round_id_2 is not None
        code, out, _ = await _launch(turn2.binding)
        assert code == 0 and b"ok-2" in out

    assert turn2.cleanup_error is None
    assert turn2.result().status == "passed"
    assert _can_acquire_round_lock(root, round_id_2)
    state2, attempts2 = _read_round_on_disk(root, round_id_2)
    assert state2 is not None and state2.finished_at is None
    assert attempts2 == {1: retention.ProcessState(state="stopped")}


async def test_marker_init_failure_falls_back_to_unmarked_round_while_runtime_io_still_fails(
    project: Path, monkeypatch: pytest.MonkeyPatch
):
    # 1. Retention lock/marker init failure -> unmarked round succeeds normally.
    publish = retention.publish_round
    released_ids = []

    def fail_publish(results_fd: int, round_id: str):
        with publish(results_fd, round_id):
            released_ids.append(round_id)
        raise OSError(errno.EIO, "simulated failure after marker publication")

    monkeypatch.setattr(retention, "publish_round", fail_publish)
    turn = _make_round(project, sys.executable, "-c", "print('unmarked-ok')")
    async with turn:
        root = turn.browser_root
        round_id = retention.parse_channel_dir_name(turn.binding.launcher.parent.name)
        assert round_id is not None
        code, out, _ = await _launch(turn.binding)
        assert code == 0 and b"unmarked-ok" in out

    assert released_ids and round_id not in released_ids
    assert turn.cleanup_error is None
    assert turn.result().status == "passed"
    assert not (root / retention.channel_dir_name(round_id)).exists()
    r_dir = root / retention.RESULTS_DIR_NAME / retention.round_dir_name(round_id)
    assert r_dir.is_dir()
    assert not (r_dir / retention.ROUND_LOCK_NAME).exists()
    assert not (r_dir / retention.ROUND_STATE_NAME).exists()

    # 2. Essential runtime I/O failure (unwritable results dir) still raises WorkerError.
    results_dir = root / retention.RESULTS_DIR_NAME
    results_dir.chmod(0o500)
    try:
        failing = _make_round(project, sys.executable, "-c", "pass")
        with pytest.raises(WorkerError) as exc_info:
            async with failing:
                pytest.fail("Should fail when results directory is not writable")
        assert exc_info.value.error.code == "browser_runtime_unavailable"
    finally:
        results_dir.chmod(0o700)


async def test_channel_cleanup_failure_sets_cleanup_error_withholds_finished_at_and_unlocks(
    project: Path, monkeypatch: pytest.MonkeyPatch
):
    real_remove = browser_round_mod._remove_channel
    leaked_channel: Path | None = None

    def fail_remove(channel: Path) -> None:
        nonlocal leaked_channel
        leaked_channel = channel
        raise PermissionError("simulated channel cleanup failure")

    monkeypatch.setattr(browser_round_mod, "_remove_channel", fail_remove)

    turn = _make_round(project, sys.executable, "-c", "print('passed-before-cleanup')")
    try:
        async with turn:
            root = turn.browser_root
            round_id = retention.parse_channel_dir_name(
                turn.binding.launcher.parent.name
            )
            assert round_id is not None
            code, out, _ = await _launch(turn.binding)
            assert code == 0 and b"passed-before-cleanup" in out

        assert turn.result().status == "passed"
        assert turn.cleanup_error is not None
        assert "simulated channel cleanup failure" in turn.cleanup_error
        assert leaked_channel is not None and leaked_channel.exists()
        assert _can_acquire_round_lock(root, round_id)
        final_state, attempts = _read_round_on_disk(root, round_id)
        assert final_state is not None and final_state.finished_at is None
        assert attempts == {1: retention.ProcessState(state="stopped")}
    finally:
        if leaked_channel is not None and leaked_channel.exists():
            real_remove(leaked_channel)
