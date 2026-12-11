"""Unit tests for TASK-003 batched retention scanning, expiry, and interrupted recovery."""

from __future__ import annotations

import errno
import os
import stat
import threading
import time
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

import pytest

from drydock_agents.core.browser import retention
from drydock_agents.core.browser.retention import (
    RETENTION_PERIOD_SECONDS,
    ROUND_LOCK_NAME,
    ROUND_STATE_NAME,
    SCAN_INTERVAL_SECONDS,
    SCAN_STATE_NAME,
    ProcessState,
    RetentionScanSession,
    RoundState,
    ScanState,
    acquire_round_lock,
    acquire_scan_lock,
    channel_dir_name,
    closing_fd,
    is_scan_due,
    open_browser_root,
    open_existing_dir,
    open_private_dir,
    publish_round,
    read_last_error,
    read_round_state,
    read_scan_state,
    round_dir_name,
    write_scan_state,
)


@pytest.fixture
def temp_profile(tmp_path: Path) -> tuple[Path, Path]:
    """Create an isolated temporary account profile and browser root."""
    account = tmp_path / "account" / ".drydock-agents"
    account.parent.mkdir(mode=0o700)
    account.mkdir(mode=0o700)
    for harness in ("claude", "codex", "agy"):
        (account / harness).mkdir(mode=0o700)
    browser = account / "browser"
    browser.mkdir(mode=0o700)
    return account.resolve(), browser.resolve()


def _seed_round(
    browser_root: Path,
    *,
    round_id: str | None = None,
    finished_at: int | None = None,
    abandoned_observed_at: int | None = None,
    attempts: dict[int, ProcessState | None] | None = None,
    with_channel: bool = False,
    extra_files: dict[str, bytes] | None = None,
) -> tuple[str, Path, Path]:
    rid = round_id or uuid4().hex
    with (
        closing_fd(open_browser_root(browser_root)) as root_fd,
        closing_fd(open_private_dir(root_fd, "results", create=True)) as results_fd,
        publish_round(results_fd, rid) as handle,
    ):
        if finished_at is not None:
            handle.mark_finished(finished_at)
        elif abandoned_observed_at is not None:
            handle.mark_abandoned_observed(abandoned_observed_at)
        for num, pstate in (attempts or {}).items():
            attempt_path = (
                browser_root / "results" / round_dir_name(rid) / f"attempt-{num}"
            )
            attempt_path.mkdir(mode=0o700, exist_ok=True)
            (attempt_path / "output.log").write_bytes(b"log\n")
            (attempt_path / "artifacts").mkdir(mode=0o700, exist_ok=True)
            if pstate is not None:
                handle.write_attempt_state(num, pstate)

    round_dir = browser_root / "results" / round_dir_name(rid)
    for rel, data in (extra_files or {}).items():
        target = round_dir / rel
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        target.write_bytes(data)

    channel_dir = browser_root / channel_dir_name(rid)
    if with_channel:
        channel_dir.mkdir(mode=0o700)
        (channel_dir / "inbox").mkdir(mode=0o700)
        (channel_dir / "replies").mkdir(mode=0o700)
        launcher = channel_dir / "request.sh"
        launcher.write_bytes(b"#!/bin/sh\n")
        launcher.chmod(0o400)
    return rid, round_dir, channel_dir


def _run_full_scan(
    browser_root: Path,
    *,
    now: int,
    batch_size: int = 32,
    budget_seconds: float = 5.0,
    stop_event: threading.Event | None = None,
    monotonic_fn: Callable[[], float] = time.monotonic,
    group_is_absent_fn: Callable[[int], bool] | None = None,
) -> RetentionScanSession:
    with RetentionScanSession(
        browser_root,
        now_fn=lambda: now,
        batch_size=batch_size,
        budget_seconds=budget_seconds,
        stop_event=stop_event,
        monotonic_fn=monotonic_fn,
        group_is_absent_fn=group_is_absent_fn,
    ) as session:
        while session.step_batch():
            pass
    return session


def _read_scan_ts(browser_root: Path) -> int | None:
    with (
        closing_fd(open_browser_root(browser_root)) as root_fd,
        closing_fd(
            open_private_dir(root_fd, ".retention", create=False)
        ) as retention_fd,
    ):
        state = read_scan_state(retention_fd)
        return state.last_scan_finished_at if state is not None else None


def test_scan_interval_168h_and_14d_retention_boundaries_with_injected_clock(
    temp_profile: tuple[Path, Path],
):
    _, browser = temp_profile
    t0 = 1_800_000_000

    assert is_scan_due(None, t0)
    assert is_scan_due(ScanState(last_scan_finished_at=t0 + 1), t0)
    assert not is_scan_due(
        ScanState(last_scan_finished_at=t0), t0 + SCAN_INTERVAL_SECONDS - 1
    )
    assert is_scan_due(ScanState(last_scan_finished_at=t0), t0 + SCAN_INTERVAL_SECONDS)

    # Seed expired (exact 14d), almost-expired (14d - 1s), and future-timestamped rounds.
    _, expired_dir, expired_ch = _seed_round(
        browser,
        finished_at=t0 - RETENTION_PERIOD_SECONDS,
        with_channel=True,
        extra_files={"attempt-1/artifacts/report.txt": b"old"},
    )
    _, keep_dir, _ = _seed_round(
        browser,
        finished_at=t0 - RETENTION_PERIOD_SECONDS + 1,
    )
    _, future_dir, _ = _seed_round(
        browser,
        finished_at=t0 + 3600,
    )

    # First scan runs and deletes exact 14d round while preserving 14d-1s and future rounds.
    first = _run_full_scan(browser, now=t0)
    assert first.outcome == "completed"
    assert _read_scan_ts(browser) == t0
    assert not expired_dir.exists()
    assert not expired_ch.exists()
    assert keep_dir.exists()
    assert future_dir.exists()

    # At 168h - 1s: scan is skipped even though keep_dir is now well past 14d.
    skipped = _run_full_scan(browser, now=t0 + SCAN_INTERVAL_SECONDS - 1)
    assert skipped.outcome == "not_due"
    assert _read_scan_ts(browser) == t0
    assert keep_dir.exists()

    # At exact 168h: scan runs and removes keep_dir while still keeping future_dir (until 14d after its timestamp).
    second = _run_full_scan(browser, now=t0 + SCAN_INTERVAL_SECONDS)
    assert second.outcome == "completed"
    assert _read_scan_ts(browser) == t0 + SCAN_INTERVAL_SECONDS
    assert not keep_dir.exists()
    assert future_dir.exists()


def test_corrupt_or_future_scan_json_triggers_rescan(temp_profile: tuple[Path, Path]):
    _, browser = temp_profile
    t0 = 1_800_000_000

    # 1. Corrupt scan.json triggers immediate rescan.
    _, expired_1, _ = _seed_round(browser, finished_at=t0 - RETENTION_PERIOD_SECONDS)
    retention_dir = browser / ".retention"
    retention_dir.mkdir(mode=0o700, exist_ok=True)
    scan_json = retention_dir / SCAN_STATE_NAME
    scan_json.write_bytes(b"{not-json")
    scan_json.chmod(0o600)

    s1 = _run_full_scan(browser, now=t0)
    assert s1.outcome == "completed"
    assert not expired_1.exists()
    assert _read_scan_ts(browser) == t0

    # 2. Future timestamp in scan.json triggers immediate rescan.
    _, expired_2, _ = _seed_round(browser, finished_at=t0 - RETENTION_PERIOD_SECONDS)
    with (
        closing_fd(open_browser_root(browser)) as root_fd,
        closing_fd(
            open_private_dir(root_fd, ".retention", create=False)
        ) as retention_fd,
    ):
        write_scan_state(retention_fd, ScanState(last_scan_finished_at=t0 + 99999))

    s2 = _run_full_scan(browser, now=t0 + 10)
    assert s2.outcome == "completed"
    assert not expired_2.exists()
    assert _read_scan_ts(browser) == t0 + 10


def test_abandoned_round_first_observation_is_preserved_across_reruns_until_14d(
    temp_profile: tuple[Path, Path],
):
    _, browser = temp_profile
    t_obs = 1_800_000_000

    rid, round_dir, ch_dir = _seed_round(
        browser,
        finished_at=None,
        attempts={
            1: ProcessState(state="stopped"),
            2: ProcessState(state="running", pgid=424242),
        },
        with_channel=True,
    )

    # First scan confirms group 424242 is absent (ESRCH): cleans channel, records abandoned_observed_at=t_obs, keeps result.
    s1 = _run_full_scan(
        browser, now=t_obs, group_is_absent_fn=lambda pgid: pgid == 424242
    )
    assert s1.outcome == "completed"
    assert not ch_dir.exists()
    assert round_dir.exists()

    with (
        closing_fd(open_browser_root(browser)) as root_fd,
        closing_fd(open_private_dir(root_fd, "results", create=False)) as res_fd,
        closing_fd(open_existing_dir(res_fd, round_dir.name)) as r_fd,
    ):
        state1 = read_round_state(r_fd, expected_round_id=rid)
    assert state1 == RoundState(
        round_id=rid, finished_at=None, abandoned_observed_at=t_obs
    )

    # Rerun 7 days later: abandoned_observed_at MUST stay t_obs, result still kept.
    s2 = _run_full_scan(
        browser,
        now=t_obs + SCAN_INTERVAL_SECONDS,
        group_is_absent_fn=lambda pgid: pgid == 424242,
    )
    assert s2.outcome == "completed"
    assert round_dir.exists()
    with (
        closing_fd(open_browser_root(browser)) as root_fd,
        closing_fd(open_private_dir(root_fd, "results", create=False)) as res_fd,
        closing_fd(open_existing_dir(res_fd, round_dir.name)) as r_fd,
    ):
        state2 = read_round_state(r_fd, expected_round_id=rid)
    assert state2 == RoundState(
        round_id=rid, finished_at=None, abandoned_observed_at=t_obs
    )

    # Rerun at 14 days from first observation: now expired and deleted!
    s3 = _run_full_scan(
        browser,
        now=t_obs + RETENTION_PERIOD_SECONDS,
        group_is_absent_fn=lambda pgid: pgid == 424242,
    )
    assert s3.outcome == "completed"
    assert not round_dir.exists()


def test_preserves_locked_live_unknown_legacy_symlinks_mounts_and_ignores_harnesses(
    temp_profile: tuple[Path, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    account, browser = temp_profile
    now = 1_800_000_000
    expired_ts = now - RETENTION_PERIOD_SECONDS - 100

    # Make all harness directories unreadable (0000); scan must not touch or enumerate them.
    harness_dirs = [account / name for name in ("claude", "codex", "agy")]
    for hdir in harness_dirs:
        hdir.chmod(0o000)

    try:
        # 1. Busy scan.lock -> lock_busy.
        with (
            closing_fd(open_browser_root(browser)) as root_fd,
            closing_fd(
                open_private_dir(root_fd, ".retention", create=True)
            ) as retention_fd,
        ):
            held = acquire_scan_lock(retention_fd)
            assert held is not None
            try:
                busy = _run_full_scan(browser, now=now)
                assert busy.outcome == "lock_busy"
            finally:
                held.release()

        # 2. Active round holding round.lock (>14d old) -> preserved.
        locked_id, locked_dir, locked_ch = _seed_round(
            browser, finished_at=expired_ts, with_channel=True
        )

        # 3. Abandoned rounds that MUST be preserved: starting, missing process.json, live/unqueryable pgid.
        _, starting_dir, starting_ch = _seed_round(
            browser,
            finished_at=None,
            attempts={1: ProcessState(state="starting")},
            with_channel=True,
        )
        _, missing_proc_dir, missing_proc_ch = _seed_round(
            browser,
            finished_at=None,
            attempts={1: None},
            with_channel=True,
        )
        _, live_group_dir, live_group_ch = _seed_round(
            browser,
            finished_at=None,
            attempts={1: ProcessState(state="running", pgid=77777)},
            with_channel=True,
        )

        # 4. Legacy unmarked round, legacy channel, orphan new-format channel, unknown item.
        legacy_round = browser / "results" / round_dir_name(uuid4().hex)
        legacy_round.mkdir(mode=0o700)
        legacy_channel = browser / "channel-legacy12"
        legacy_channel.mkdir(mode=0o700)
        orphan_channel = browser / channel_dir_name(uuid4().hex)
        orphan_channel.mkdir(mode=0o700)
        unknown_dir = browser / "unknown-dir"
        unknown_dir.mkdir(mode=0o700)

        # 5. External targets pointed to by symlinks inside an expired round & top-level symlinks.
        outside = tmp_path / "external-targets"
        outside.mkdir(mode=0o700)
        ext_file = outside / "precious.txt"
        ext_file.write_text("keep-me")
        ext_dir = outside / "precious-dir"
        ext_dir.mkdir(mode=0o700)
        ext_nested = ext_dir / "nested.txt"
        ext_nested.write_text("keep-nested")

        _, sym_inside_dir, _ = _seed_round(browser, finished_at=expired_ts)
        (sym_inside_dir / "ext-file-link").symlink_to(ext_file)
        (sym_inside_dir / "ext-dir-link").symlink_to(ext_dir)

        sym_top_round = browser / "results" / round_dir_name(uuid4().hex)
        sym_top_round.symlink_to(ext_dir)
        sym_top_channel = browser / channel_dir_name(uuid4().hex)
        sym_top_channel.symlink_to(ext_dir)

        # 6. Cross-mount subdirectory inside an expired round -> preserved & recorded with EXDEV.
        mount_id, mount_round_dir, _ = _seed_round(
            browser,
            finished_at=expired_ts,
            extra_files={"normal.txt": b"remove-me"},
        )
        cross_mount_sub = mount_round_dir / "mounted-sub"
        cross_mount_sub.mkdir(mode=0o700)
        (cross_mount_sub / "mounted-file.txt").write_text("do-not-delete")
        cross_mount_ino = cross_mount_sub.lstat().st_ino

        real_mount_identity = retention.mount_identity

        def fake_mount_identity(fd: int) -> int:
            if os.fstat(fd).st_ino == cross_mount_ino:
                return real_mount_identity(fd) + 999
            return real_mount_identity(fd)

        monkeypatch.setattr(retention, "mount_identity", fake_mount_identity)

        # Hold round.lock for locked_id during the entire scan.
        with (
            closing_fd(open_browser_root(browser)) as root_fd,
            closing_fd(open_private_dir(root_fd, "results", create=False)) as res_fd,
            closing_fd(open_existing_dir(res_fd, locked_dir.name)) as l_fd,
        ):
            round_lock = acquire_round_lock(l_fd)
            assert round_lock is not None
            try:
                session = _run_full_scan(
                    browser,
                    now=now,
                    batch_size=4,
                    group_is_absent_fn=lambda _pgid: False,
                )
            finally:
                round_lock.release()

        assert session.outcome == "completed"
        assert session.batches_run > 1

        # Preserved items:
        assert locked_dir.exists() and locked_ch.exists()
        assert starting_dir.exists() and starting_ch.exists()
        assert missing_proc_dir.exists() and missing_proc_ch.exists()
        assert live_group_dir.exists() and live_group_ch.exists()
        assert legacy_round.exists() and not (legacy_round / ROUND_LOCK_NAME).exists()
        assert legacy_channel.exists()
        assert orphan_channel.exists()
        assert unknown_dir.exists()

        # Expired round with internal symlinks was removed, while external targets are untouched!
        assert not sym_inside_dir.exists()
        assert ext_file.read_text() == "keep-me"
        assert ext_nested.read_text() == "keep-nested"
        assert sym_top_round.is_symlink()
        assert sym_top_channel.is_symlink()

        # Cross-mount round moved to deleting/, normal.txt deleted, mounted-sub preserved & logged EXDEV.
        deleting_mount_dir = browser / ".retention" / "deleting" / mount_id
        assert not mount_round_dir.exists()
        assert not (deleting_mount_dir / "normal.txt").exists()
        assert (
            deleting_mount_dir / "mounted-sub" / "mounted-file.txt"
        ).read_text() == "do-not-delete"

        with (
            closing_fd(open_browser_root(browser)) as root_fd,
            closing_fd(
                open_private_dir(root_fd, ".retention", create=False)
            ) as retention_fd,
        ):
            err = read_last_error(retention_fd)
        assert err is not None
        assert err.errno == errno.EXDEV
        assert err.item == f".retention/deleting/{mount_id}/mounted-sub"
    finally:
        for hdir in harness_dirs:
            hdir.chmod(0o700)


def test_stop_after_rename_mid_delete_and_before_commit_resumes_cleanly(
    temp_profile: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
):
    _, browser = temp_profile
    t_prev = 1_790_000_000
    t_now = t_prev + SCAN_INTERVAL_SECONDS

    # Seed previous scan timestamp.
    with (
        closing_fd(open_browser_root(browser)) as root_fd,
        closing_fd(
            open_private_dir(root_fd, ".retention", create=True)
        ) as retention_fd,
    ):
        write_scan_state(retention_fd, ScanState(last_scan_finished_at=t_prev))

    # Seed expired round with many files so deletion spans multiple small batches.
    rid, round_dir, _ = _seed_round(
        browser,
        finished_at=t_now - RETENTION_PERIOD_SECONDS - 10,
        extra_files={f"attempt-1/artifacts/f{i}.txt": b"payload" for i in range(12)},
    )

    # 1. Stop immediately AFTER atomic rename to .retention/deleting/<uuid> (before deleting contents).
    stop_after_rename = threading.Event()
    real_rename = retention.os.rename

    def stop_once_rename(*args, **kwargs):
        real_rename(*args, **kwargs)
        stop_after_rename.set()

    monkeypatch.setattr(retention.os, "rename", stop_once_rename)
    s1 = _run_full_scan(browser, now=t_now, batch_size=2, stop_event=stop_after_rename)
    monkeypatch.setattr(retention.os, "rename", real_rename)

    assert s1.outcome == "stopped"
    assert _read_scan_ts(browser) == t_prev  # scan.json NOT updated!
    deleting_path = browser / ".retention" / "deleting" / rid
    assert not round_dir.exists()
    assert deleting_path.is_dir()

    # 2. Resume with small batch_size, delete partway (including removing round.json), then stop mid-delete!
    (deleting_path / ROUND_STATE_NAME).unlink()
    stop_mid_delete = threading.Event()
    with RetentionScanSession(
        browser, now_fn=lambda: t_now, batch_size=2, stop_event=stop_mid_delete
    ) as s2:
        assert s2.step_batch() is True
        assert s2.step_batch() is True
        stop_mid_delete.set()
        assert s2.step_batch() is False
        assert s2.outcome == "stopped"

    assert _read_scan_ts(browser) == t_prev  # still NOT updated!
    assert deleting_path.exists()  # partially deleted, ready to resume

    # 3. Run until right before commit by exhausting soft monotonic budget -> still does NOT commit!
    ticks = iter([0.0, 0.1, 0.2, 10.0, 10.0, 10.0])
    s3 = _run_full_scan(
        browser,
        now=t_now,
        batch_size=3,
        budget_seconds=1.0,
        monotonic_fn=lambda: next(ticks, 10.0),
    )
    assert s3.outcome == "budget_exhausted"
    assert _read_scan_ts(browser) == t_prev

    # 4. Full rerun finishes deleting the remaining entries and commits t_now!
    s4 = _run_full_scan(browser, now=t_now, batch_size=4)
    assert s4.outcome == "completed"
    assert not deleting_path.exists()
    assert _read_scan_ts(browser) == t_now


def test_single_item_failure_commits_while_overall_traversal_failure_keeps_prev_scan_ts(
    temp_profile: tuple[Path, Path],
):
    _, browser = temp_profile
    t_prev = 1_790_000_000
    t_now = t_prev + SCAN_INTERVAL_SECONDS

    with (
        closing_fd(open_browser_root(browser)) as root_fd,
        closing_fd(
            open_private_dir(root_fd, ".retention", create=True)
        ) as retention_fd,
    ):
        write_scan_state(retention_fd, ScanState(last_scan_finished_at=t_prev))

    # Case A: Single-item failure (destination already exists in deleting/ with non-empty preserved blocker).
    # Create a colliding deleting/<rid_conflict> whose internal dir is read-only so it stays on disk,
    # causing EEXIST when trying to rename results/drydock-browser-<rid_conflict>.
    rid_conflict, conflict_dir, _ = _seed_round(
        browser, finished_at=t_now - RETENTION_PERIOD_SECONDS - 5
    )
    _, good_expired_dir, _ = _seed_round(
        browser, finished_at=t_now - RETENTION_PERIOD_SECONDS - 5
    )

    deleting_root = browser / ".retention" / "deleting"
    deleting_root.mkdir(mode=0o700, exist_ok=True)
    deleting_conflict = deleting_root / rid_conflict
    deleting_conflict.mkdir(mode=0o700)
    locked_sub = deleting_conflict / "ro"
    locked_sub.mkdir(mode=0o700)
    (locked_sub / "stuck").write_text("x")
    locked_sub.chmod(0o500)
    try:
        s_single = _run_full_scan(browser, now=t_now)
        # Single-item failure skips the conflicting round, deletes other expired rounds, AND commits!
        assert s_single.outcome == "completed"
        assert conflict_dir.exists()
        assert not good_expired_dir.exists()
        assert _read_scan_ts(browser) == t_now
        with (
            closing_fd(open_browser_root(browser)) as root_fd,
            closing_fd(
                open_private_dir(root_fd, ".retention", create=False)
            ) as retention_fd,
        ):
            err = read_last_error(retention_fd)
        assert err is not None and err.errno == errno.EEXIST
    finally:
        locked_sub.chmod(0o700)

    # Case B: Overall traversal failure (results/ permissions broken to 0755 -> cannot safely open results/).
    t_next = t_now + SCAN_INTERVAL_SECONDS
    results_dir = browser / "results"
    results_dir.chmod(0o755)
    try:
        s_overall = _run_full_scan(browser, now=t_next)
        assert s_overall.outcome == "traversal_error"
        # Overall traversal failure MUST preserve previous last_scan_finished_at!
        assert _read_scan_ts(browser) == t_now
        with (
            closing_fd(open_browser_root(browser)) as root_fd,
            closing_fd(
                open_private_dir(root_fd, ".retention", create=False)
            ) as retention_fd,
        ):
            err = read_last_error(retention_fd)
        assert err is not None and err.item == "results"
    finally:
        results_dir.chmod(0o700)

    # Confirm scan.lock is unlocked and diagnostic permissions remain 0600.
    assert (
        stat.S_IMODE((browser / ".retention" / SCAN_STATE_NAME).lstat().st_mode)
        == 0o600
    )


def test_channel_cleanup_failure_preserves_expired_result_and_root_scandir_error_skips_commit(
    temp_profile: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
):
    _, browser = temp_profile
    t_prev = 1_790_000_000
    t_now = t_prev + SCAN_INTERVAL_SECONDS

    with (
        closing_fd(open_browser_root(browser)) as root_fd,
        closing_fd(
            open_private_dir(root_fd, ".retention", create=True)
        ) as retention_fd,
    ):
        write_scan_state(retention_fd, ScanState(last_scan_finished_at=t_prev))

    # 1. Expired round whose paired channel cannot be removed (read-only subdir) -> result preserved!
    _, result_dir, ch_dir = _seed_round(
        browser,
        finished_at=t_now - RETENTION_PERIOD_SECONDS - 10,
        with_channel=True,
    )
    ro_dir = ch_dir / "inbox"
    (ro_dir / "stuck.json").write_text("{}")
    ro_dir.chmod(0o500)
    try:
        s1 = _run_full_scan(browser, now=t_now)
        assert s1.outcome == "completed"
        assert result_dir.exists()
        assert ch_dir.exists()
        assert _read_scan_ts(browser) == t_now
    finally:
        ro_dir.chmod(0o700)

    # 2. Root scandir failure -> overall traversal error, preserves previous scan.json!
    t_next = t_now + SCAN_INTERVAL_SECONDS
    real_scandir = retention.os.scandir
    root_ino = browser.lstat().st_ino

    def fail_root_scandir(path):
        if isinstance(path, int) and os.fstat(path).st_ino == root_ino:
            raise OSError(errno.EIO, "simulated root enumeration failure")
        return real_scandir(path)

    monkeypatch.setattr(retention.os, "scandir", fail_root_scandir)
    s2 = _run_full_scan(browser, now=t_next)
    assert s2.outcome == "traversal_error"
    assert _read_scan_ts(browser) == t_now


def test_first_scan_walks_unmarked_entries_without_adopting_them(
    temp_profile, monkeypatch
):
    _, browser = temp_profile
    nested = browser / "custom" / "reports"
    nested.mkdir(parents=True)
    report = nested / "report.log"
    report.write_text("user-managed")
    os.utime(report, (1, 1))
    _, managed, _ = _seed_round(browser, finished_at=100)
    # Even a valid marker copied into an unrelated directory cannot enroll it.
    (nested / ROUND_STATE_NAME).write_bytes((managed / ROUND_STATE_NAME).read_bytes())
    (nested / ROUND_STATE_NAME).chmod(0o600)
    visited = set()
    scandir = retention.os.scandir

    def observe(fd):
        visited.add(os.fstat(fd).st_ino)
        return scandir(fd)

    monkeypatch.setattr(retention.os, "scandir", observe)
    now = RETENTION_PERIOD_SECONDS + 100
    for timestamp in (now, now + SCAN_INTERVAL_SECONDS):
        assert _run_full_scan(browser, now=timestamp).outcome == "completed"
        assert nested.stat().st_ino in visited
        assert _read_scan_ts(browser) == timestamp
        assert report.read_text() == "user-managed"
        assert not (nested / ROUND_LOCK_NAME).exists()
        visited.clear()
    assert not managed.exists()
