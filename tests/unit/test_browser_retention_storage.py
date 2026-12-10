"""Unit tests for TASK-001 browser retention storage contract, schemas, and boundaries."""

from __future__ import annotations

import errno
import json
import os
import stat
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

import pytest

from drydock_agents.core import profiles
from drydock_agents.core.browser import files, retention
from drydock_agents.core.browser.retention import (
    DELETING_DIR_NAME,
    LAST_ERROR_NAME,
    MAINTENANCE_DIR_NAME,
    PROCESS_STATE_NAME,
    RESULTS_DIR_NAME,
    ROUND_LOCK_NAME,
    ROUND_STATE_NAME,
    SCAN_LOCK_NAME,
    SCAN_STATE_NAME,
    SCHEMA_VERSION,
    LastErrorRecord,
    ProcessState,
    RoundState,
    ScanState,
    acquire_round_lock,
    acquire_scan_lock,
    attempt_dir_name,
    channel_dir_name,
    closing_fd,
    from_utc_seconds,
    is_valid_round_id,
    open_browser_root,
    open_existing_dir,
    open_locked_round,
    open_private_dir,
    parse_attempt_dir_name,
    parse_channel_dir_name,
    parse_round_dir_name,
    publish_round,
    read_last_error,
    read_process_state,
    read_round_state,
    read_scan_state,
    round_dir_name,
    utc_now_seconds,
    verify_same_entry,
    write_last_error,
    write_process_state,
    write_round_state,
    write_scan_state,
)


@pytest.fixture
def browser_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create an isolated temporary profile browser root without touching real data."""
    home = tmp_path / "account"
    home.mkdir(mode=0o700)
    profile = home / ".drydock-agents"
    profile.mkdir(mode=0o700)
    root = profile / "browser"
    root.mkdir(mode=0o700)
    monkeypatch.setattr(profiles, "account_home", lambda: home)
    return root.resolve()


def _write_raw_control(path: Path, data: bytes, *, mode: int = 0o600) -> None:
    path.write_bytes(data)
    path.chmod(mode)


def _create_lock_file(path: Path, *, mode: int = 0o600) -> None:
    path.write_bytes(b"")
    path.chmod(mode)


def test_reuses_files_module_open_flags():
    assert (retention._OPEN_DIR_FLAGS & files.DIRECTORY) == files.DIRECTORY
    assert (retention._OPEN_READ_FILE_FLAGS & files.READ_FILE) == files.READ_FILE


def test_uuid_and_name_parsing_strictly_matches_lld():
    valid_id = "0123456789abcdef0123456789abcdef"
    assert is_valid_round_id(valid_id)
    assert round_dir_name(valid_id) == f"drydock-browser-{valid_id}"
    assert parse_round_dir_name(f"drydock-browser-{valid_id}") == valid_id
    assert channel_dir_name(valid_id) == f"channel-{valid_id}"
    assert parse_channel_dir_name(f"channel-{valid_id}") == valid_id

    invalid_ids: list[object] = [
        "",
        "0123456789abcdef0123456789abcde",  # 31 chars
        "0123456789abcdef0123456789abcdef0",  # 33 chars
        "0123456789ABCDEF0123456789abcdef",  # uppercase
        str(uuid4()),  # hyphens
        "0123456789abcdef0123456789abcdeg",  # non-hex
        "０" * 32,  # non-ASCII digits
        12345,
        None,
    ]
    for bad in invalid_ids:
        assert not is_valid_round_id(bad)

    assert parse_round_dir_name("drydock-browser-legacy") is None
    assert parse_round_dir_name(f"drydock-browser-{valid_id.upper()}") is None
    assert parse_round_dir_name(f"other-{valid_id}") is None
    assert parse_channel_dir_name("channel-ab12cd34") is None
    assert parse_channel_dir_name(f"channel-{valid_id.upper()}") is None

    assert attempt_dir_name(1) == "attempt-1"
    assert attempt_dir_name(42) == "attempt-42"
    assert parse_attempt_dir_name("attempt-1") == 1
    assert parse_attempt_dir_name("attempt-42") == 42
    for bad_attempt in ("attempt-0", "attempt-01", "attempt--1", "attempt-1a", "other"):
        assert parse_attempt_dir_name(bad_attempt) is None
    for bad_num in (0, -1, True):
        with pytest.raises(ValueError):
            attempt_dir_name(bad_num)


def test_utc_timestamp_conversions_and_validation():
    aware_plus_8 = datetime(
        2026, 12, 10, 22, 30, 15, tzinfo=timezone(timedelta(hours=8))
    )
    expected_utc = datetime(2026, 12, 10, 14, 30, 15, tzinfo=UTC)
    seconds = utc_now_seconds(aware_plus_8)
    assert type(seconds) is int
    assert seconds == int(expected_utc.timestamp())
    assert from_utc_seconds(seconds) == expected_utc
    assert from_utc_seconds(0) == datetime(1970, 1, 1, 0, 0, 0, tzinfo=UTC)

    with pytest.raises(ValueError):
        utc_now_seconds(datetime(2026, 12, 10, 14, 30, 15))  # naive datetime
    with pytest.raises(ValueError):
        utc_now_seconds(datetime(1969, 12, 31, 23, 59, 59, tzinfo=UTC))
    for bad in (-1, True, False, 1.5, "1700000000"):
        with pytest.raises(ValueError):
            from_utc_seconds(cast(Any, bad))


def test_round_trip_valid_states_permissions_and_fixed_lock_inodes(browser_root: Path):
    round_id = uuid4().hex
    t_scan = 1_796_900_000
    t_finish = 1_796_900_500
    t_err = 1_796_900_900

    with closing_fd(open_browser_root(browser_root)) as root_fd:
        assert not os.get_inheritable(root_fd)

        with closing_fd(
            open_private_dir(root_fd, MAINTENANCE_DIR_NAME, create=True)
        ) as retention_fd:
            assert not os.get_inheritable(retention_fd)
            assert (
                stat.S_IMODE((browser_root / MAINTENANCE_DIR_NAME).lstat().st_mode)
                == 0o700
            )

            with closing_fd(
                open_private_dir(retention_fd, DELETING_DIR_NAME, create=True)
            ) as deleting_fd:
                assert not os.get_inheritable(deleting_fd)
                assert (
                    stat.S_IMODE(
                        (browser_root / MAINTENANCE_DIR_NAME / DELETING_DIR_NAME)
                        .lstat()
                        .st_mode
                    )
                    == 0o700
                )

            scan_lock = acquire_scan_lock(retention_fd)
            assert scan_lock is not None
            try:
                assert not os.get_inheritable(scan_lock.fd)
                scan_lock_path = browser_root / MAINTENANCE_DIR_NAME / SCAN_LOCK_NAME
                assert stat.S_IMODE(scan_lock_path.lstat().st_mode) == 0o600
                lock_ino_before = scan_lock_path.lstat().st_ino

                assert read_scan_state(retention_fd) is None
                scan_ts = utc_now_seconds(
                    datetime.fromtimestamp(t_scan, tz=UTC).astimezone(
                        timezone(timedelta(hours=8))
                    )
                )
                written_scan = ScanState(last_scan_finished_at=scan_ts)
                write_scan_state(retention_fd, written_scan)
                assert read_scan_state(retention_fd) == ScanState(
                    last_scan_finished_at=t_scan
                )
                scan_state_path = browser_root / MAINTENANCE_DIR_NAME / SCAN_STATE_NAME
                assert stat.S_IMODE(scan_state_path.lstat().st_mode) == 0o600
                scan_ino_1 = scan_state_path.lstat().st_ino

                # Updating scan.json replaces the state file atomically while scan.lock keeps its inode.
                write_scan_state(
                    retention_fd, ScanState(last_scan_finished_at=t_scan + 10)
                )
                assert read_scan_state(retention_fd) == ScanState(
                    last_scan_finished_at=t_scan + 10
                )
                assert scan_lock_path.lstat().st_ino == lock_ino_before
                assert scan_state_path.lstat().st_ino != scan_ino_1

                # Last-error diagnostic round-trip.
                err_record = LastErrorRecord(
                    recorded_at=t_err,
                    item=f"results/{round_dir_name(round_id)}",
                    errno=errno.EPERM,
                )
                write_last_error(retention_fd, err_record)
                assert read_last_error(retention_fd) == err_record
                assert (
                    stat.S_IMODE(
                        (browser_root / MAINTENANCE_DIR_NAME / LAST_ERROR_NAME)
                        .lstat()
                        .st_mode
                    )
                    == 0o600
                )
            finally:
                scan_lock.release()
                # Release is idempotent and does not unlink scan.lock.
                scan_lock.release()
                assert scan_lock.closed
            assert (browser_root / MAINTENANCE_DIR_NAME / SCAN_LOCK_NAME).exists()

        # Publish a new v1 round, write attempt process states, then finish and re-open as reader.
        with closing_fd(
            open_private_dir(root_fd, RESULTS_DIR_NAME, create=True)
        ) as results_fd:
            assert (
                stat.S_IMODE((browser_root / RESULTS_DIR_NAME).lstat().st_mode) == 0o700
            )
            r_dir = browser_root / RESULTS_DIR_NAME / round_dir_name(round_id)

            with publish_round(results_fd, round_id) as handle:
                assert not os.get_inheritable(handle.round_fd)
                assert not os.get_inheritable(handle.lock.fd)
                assert stat.S_IMODE(r_dir.lstat().st_mode) == 0o700
                assert stat.S_IMODE((r_dir / ROUND_LOCK_NAME).lstat().st_mode) == 0o600
                assert stat.S_IMODE((r_dir / ROUND_STATE_NAME).lstat().st_mode) == 0o600
                assert handle.state == RoundState(
                    round_id=round_id, finished_at=None, abandoned_observed_at=None
                )
                round_lock_ino = (r_dir / ROUND_LOCK_NAME).lstat().st_ino

                # While writer holds the lock, reader cannot acquire it.
                assert open_locked_round(results_fd, round_dir_name(round_id)) is None

                # Attempt process state round-trip: starting -> running(pgid) -> stopped.
                handle.write_attempt_state(
                    1, ProcessState(state="starting"), create_dir=True
                )
                attempt_dir = r_dir / "attempt-1"
                assert stat.S_IMODE(attempt_dir.lstat().st_mode) == 0o700
                assert (
                    stat.S_IMODE((attempt_dir / PROCESS_STATE_NAME).lstat().st_mode)
                    == 0o600
                )
                assert handle.read_attempt_state(1) == ProcessState(state="starting")

                handle.write_attempt_state(1, ProcessState(state="running", pgid=12345))
                assert handle.read_attempt_state(1) == ProcessState(
                    state="running", pgid=12345
                )

                handle.write_attempt_state(1, ProcessState(state="stopped"))
                assert handle.read_attempt_state(1) == ProcessState(state="stopped")

                finished = handle.mark_finished(t_finish)
                assert finished == RoundState(
                    round_id=round_id,
                    finished_at=t_finish,
                    abandoned_observed_at=None,
                )
                assert finished.effective_ended_at == t_finish
                assert (r_dir / ROUND_LOCK_NAME).lstat().st_ino == round_lock_ino

                # mark_finished is idempotent: preserves original timestamp without rewriting round.json.
                state_ino = (r_dir / ROUND_STATE_NAME).lstat().st_ino
                repeated = handle.mark_finished(t_finish + 999)
                assert repeated == finished
                assert (r_dir / ROUND_STATE_NAME).lstat().st_ino == state_ino

            assert handle.closed
            handle.release()  # idempotent

            # Reader opens the now-unlocked round and sees verified v1 state.
            opened_reader = open_locked_round(results_fd, round_dir_name(round_id))
            assert opened_reader is not None
            with opened_reader as reader:
                assert reader.round_id == round_id
                assert reader.state == RoundState(
                    round_id=round_id,
                    finished_at=t_finish,
                    abandoned_observed_at=None,
                )
                assert reader.read_attempt_state(1) == ProcessState(state="stopped")
                with pytest.raises(ValueError):
                    reader.mark_abandoned_observed(t_finish + 100)


def test_publish_round_uses_exclusive_mkdir_and_refuses_existing_dir(
    browser_root: Path,
):
    round_id = uuid4().hex
    results_path = browser_root / RESULTS_DIR_NAME
    results_path.mkdir(mode=0o700)
    existing_dir = results_path / round_dir_name(round_id)
    existing_dir.mkdir(mode=0o700)
    sentinel = existing_dir / "legacy-artifact.txt"
    sentinel.write_text("do not adopt")

    with (
        closing_fd(open_browser_root(browser_root)) as root_fd,
        closing_fd(
            open_private_dir(root_fd, RESULTS_DIR_NAME, create=False)
        ) as results_fd,
    ):
        with pytest.raises(FileExistsError):
            publish_round(results_fd, round_id)

    # Legacy directory was never taken over, locked, or stamped with round.json.
    assert sentinel.read_text() == "do not adopt"
    assert not (existing_dir / ROUND_LOCK_NAME).exists()
    assert not (existing_dir / ROUND_STATE_NAME).exists()


def test_reload_state_invalid_disables_subsequent_marks(browser_root: Path):
    round_id = uuid4().hex
    with (
        closing_fd(open_browser_root(browser_root)) as root_fd,
        closing_fd(
            open_private_dir(root_fd, RESULTS_DIR_NAME, create=True)
        ) as results_fd,
        publish_round(results_fd, round_id) as handle,
    ):
        state_path = (
            browser_root
            / RESULTS_DIR_NAME
            / round_dir_name(round_id)
            / ROUND_STATE_NAME
        )

        # Corrupt round.json on disk; reload_state must invalidate cached state and forbid marking.
        corrupt_bytes = b"{corrupt"
        _write_raw_control(state_path, corrupt_bytes)
        assert handle.reload_state() is None
        assert handle.state is None

        with pytest.raises(ValueError):
            handle.mark_finished(1_796_900_500)
        with pytest.raises(ValueError):
            handle.mark_abandoned_observed(1_796_900_500)
        assert state_path.read_bytes() == corrupt_bytes

    # Also verify reload_state invalidates state if read_round_state raises OSError (e.g. symlink).
    round_id_2 = uuid4().hex
    outside_json = browser_root.parent / "outside.json"
    _write_raw_control(
        outside_json,
        json.dumps(RoundState(round_id=round_id_2).to_dict()).encode(),
    )
    with (
        closing_fd(open_browser_root(browser_root)) as root_fd,
        closing_fd(
            open_private_dir(root_fd, RESULTS_DIR_NAME, create=False)
        ) as results_fd,
        publish_round(results_fd, round_id_2) as handle,
    ):
        state_path = (
            browser_root
            / RESULTS_DIR_NAME
            / round_dir_name(round_id_2)
            / ROUND_STATE_NAME
        )
        state_path.unlink()
        state_path.symlink_to(outside_json)
        with pytest.raises(OSError) as exc_info:
            handle.reload_state()
        assert exc_info.value.errno == errno.ELOOP
        assert handle.state is None
        with pytest.raises(ValueError):
            handle.mark_finished(1_796_900_600)
        with pytest.raises(ValueError):
            handle.mark_abandoned_observed(1_796_900_600)


def test_abandoned_observed_preserves_first_timestamp_and_rejects_finished_conflict(
    browser_root: Path,
):
    round_id = uuid4().hex
    with (
        closing_fd(open_browser_root(browser_root)) as root_fd,
        closing_fd(
            open_private_dir(root_fd, RESULTS_DIR_NAME, create=True)
        ) as results_fd,
    ):
        with publish_round(results_fd, round_id):
            # Simulate runner exiting without marking finished_at.
            pass

        opened_reader = open_locked_round(results_fd, round_dir_name(round_id))
        assert opened_reader is not None
        with opened_reader as reader:
            assert reader.state is not None
            assert reader.state.finished_at is None
            assert reader.state.abandoned_observed_at is None

            first = reader.mark_abandoned_observed(1_796_901_000)
            assert first == RoundState(
                round_id=round_id,
                finished_at=None,
                abandoned_observed_at=1_796_901_000,
            )
            # Subsequent call preserves original observation timestamp.
            second = reader.mark_abandoned_observed(1_796_999_999)
            assert second == first
            assert reader.reload_state() == first
            with pytest.raises(ValueError):
                reader.mark_finished(1_796_999_999)


def test_legacy_unmarked_corrupt_and_mismatched_rounds_are_not_deletion_candidates(
    browser_root: Path,
):
    results_path = browser_root / RESULTS_DIR_NAME
    results_path.mkdir(mode=0o700)

    # 1. Legacy round directory: valid UUID name, no round.lock and no round.json.
    legacy_id = uuid4().hex
    legacy_dir = results_path / round_dir_name(legacy_id)
    legacy_dir.mkdir(mode=0o700)
    (legacy_dir / "attempt-1").mkdir(mode=0o700)

    # 2. Directory with non-UUID / legacy name.
    bad_name_dir = results_path / "drydock-browser-not-a-uuid"
    bad_name_dir.mkdir(mode=0o700)

    # 3. Lock exists, round.json missing (e.g. crash before publish).
    no_json_id = uuid4().hex
    no_json_dir = results_path / round_dir_name(no_json_id)
    no_json_dir.mkdir(mode=0o700)
    _create_lock_file(no_json_dir / ROUND_LOCK_NAME)

    # 3b. Valid round.json exists, but round.lock is missing: scanner must NOT create a lock.
    no_lock_id = uuid4().hex
    no_lock_dir = results_path / round_dir_name(no_lock_id)
    no_lock_dir.mkdir(mode=0o700)
    _write_raw_control(
        no_lock_dir / ROUND_STATE_NAME,
        json.dumps(
            RoundState(round_id=no_lock_id, finished_at=1_700_000_000).to_dict()
        ).encode(),
    )

    # 4. Various invalid/corrupt/old-version/mismatched/contradictory round.json payloads.
    invalid_cases: list[bytes] = [
        b"not valid json {",
        b"\xff\xfe\x00",
        b"[]",
        b'{"version":1,"version":1,"round_id":"'
        + uuid4().hex.encode()
        + b'","finished_at":null,"abandoned_observed_at":null}',
        json.dumps(
            {
                "version": 0,
                "round_id": uuid4().hex,
                "finished_at": 100,
                "abandoned_observed_at": None,
            }
        ).encode(),
        json.dumps(
            {
                "version": 2,
                "round_id": uuid4().hex,
                "finished_at": 100,
                "abandoned_observed_at": None,
            }
        ).encode(),
        json.dumps(
            {
                "version": True,
                "round_id": uuid4().hex,
                "finished_at": 100,
                "abandoned_observed_at": None,
            }
        ).encode(),
    ]

    bad_round_dirs: list[Path] = []
    for payload in invalid_cases:
        rid = uuid4().hex
        rdir = results_path / round_dir_name(rid)
        rdir.mkdir(mode=0o700)
        _create_lock_file(rdir / ROUND_LOCK_NAME)
        _write_raw_control(rdir / ROUND_STATE_NAME, payload)
        bad_round_dirs.append(rdir)

    semantic_factories = [
        lambda rid: {
            "version": SCHEMA_VERSION,
            "round_id": uuid4().hex,  # mismatched UUID
            "finished_at": 100,
            "abandoned_observed_at": None,
        },
        lambda rid: {
            "version": SCHEMA_VERSION,
            "round_id": rid,
            "finished_at": 100,
            "abandoned_observed_at": 200,  # contradictory: both set
        },
        lambda rid: {
            "version": SCHEMA_VERSION,
            "round_id": rid,
            "finished_at": 100,
            "abandoned_observed_at": None,
            "extra": "unknown",
        },
        lambda rid: {
            "version": SCHEMA_VERSION,
            "round_id": rid,
            "finished_at": True,
            "abandoned_observed_at": None,
        },
        lambda rid: {
            "version": SCHEMA_VERSION,
            "round_id": rid,
            "finished_at": 100.5,
            "abandoned_observed_at": None,
        },
        lambda rid: {
            "version": SCHEMA_VERSION,
            "round_id": rid,
            "finished_at": -5,
            "abandoned_observed_at": None,
        },
        lambda rid: {
            "version": SCHEMA_VERSION,
            "round_id": rid,
            "finished_at": "100",
            "abandoned_observed_at": None,
        },
        lambda rid: {
            "version": SCHEMA_VERSION,
            "round_id": rid,
            "finished_at": None,
        },
    ]
    for factory in semantic_factories:
        rid = uuid4().hex
        rdir = results_path / round_dir_name(rid)
        rdir.mkdir(mode=0o700)
        _create_lock_file(rdir / ROUND_LOCK_NAME)
        _write_raw_control(rdir / ROUND_STATE_NAME, json.dumps(factory(rid)).encode())
        bad_round_dirs.append(rdir)

    with (
        closing_fd(open_browser_root(browser_root)) as root_fd,
        closing_fd(
            open_private_dir(root_fd, RESULTS_DIR_NAME, create=False)
        ) as results_fd,
    ):
        assert open_locked_round(results_fd, legacy_dir.name) is None
        # Scanner MUST NOT create round.lock on unmarked directories.
        assert not (legacy_dir / ROUND_LOCK_NAME).exists()

        assert open_locked_round(results_fd, bad_name_dir.name) is None
        assert not (bad_name_dir / ROUND_LOCK_NAME).exists()

        assert open_locked_round(results_fd, no_json_dir.name) is None

        assert open_locked_round(results_fd, no_lock_dir.name) is None
        assert not (no_lock_dir / ROUND_LOCK_NAME).exists()

        for rdir in bad_round_dirs:
            assert open_locked_round(results_fd, rdir.name) is None, (
                f"Unexpectedly accepted {rdir}"
            )


def test_open_locked_round_skips_symlinks_and_non_directories(
    browser_root: Path, tmp_path: Path
):
    results_path = browser_root / RESULTS_DIR_NAME
    results_path.mkdir(mode=0o700)

    # Create a real valid round directory OUTSIDE results/ and symlink to it.
    outside_round_id = uuid4().hex
    outside_dir = tmp_path / "outside-round"
    outside_dir.mkdir(mode=0o700)
    _create_lock_file(outside_dir / ROUND_LOCK_NAME)
    _write_raw_control(
        outside_dir / ROUND_STATE_NAME,
        json.dumps(
            RoundState(round_id=outside_round_id, finished_at=1_700_000_000).to_dict()
        ).encode(),
    )

    sym_to_dir = round_dir_name(outside_round_id)
    (results_path / sym_to_dir).symlink_to(outside_dir)

    sym_dangling = round_dir_name(uuid4().hex)
    (results_path / sym_dangling).symlink_to(tmp_path / "does-not-exist")

    regular_file = round_dir_name(uuid4().hex)
    _write_raw_control(results_path / regular_file, b"not a directory")

    fifo_entry = round_dir_name(uuid4().hex)
    os.mkfifo(results_path / fifo_entry, 0o600)

    with (
        closing_fd(open_browser_root(browser_root)) as root_fd,
        closing_fd(
            open_private_dir(root_fd, RESULTS_DIR_NAME, create=False)
        ) as results_fd,
    ):
        assert open_locked_round(results_fd, sym_to_dir) is None
        assert open_locked_round(results_fd, sym_dangling) is None
        assert open_locked_round(results_fd, regular_file) is None
        assert open_locked_round(results_fd, fifo_entry) is None


def test_invalid_scan_and_process_states_return_none(browser_root: Path):
    with (
        closing_fd(open_browser_root(browser_root)) as root_fd,
        closing_fd(
            open_private_dir(root_fd, MAINTENANCE_DIR_NAME, create=True)
        ) as retention_fd,
    ):
        scan_path = browser_root / MAINTENANCE_DIR_NAME / SCAN_STATE_NAME
        for bad_scan in (
            b"{corrupt",
            b'{"version":2,"last_scan_finished_at":100}',
            b'{"version":1,"last_scan_finished_at":null}',
            b'{"version":1,"last_scan_finished_at":true}',
            b'{"version":1,"last_scan_finished_at":-1}',
            b'{"version":1,"last_scan_finished_at":100,"extra":1}',
            b'{"version":1,"last_scan_finished_at":100,"last_scan_finished_at":200}',
            b"{" + b" " * 20000 + b"}",
        ):
            _write_raw_control(scan_path, bad_scan)
            assert read_scan_state(retention_fd) is None

    attempt_dir = browser_root / "attempt-check"
    attempt_dir.mkdir(mode=0o700)
    with closing_fd(open_browser_root(browser_root)) as root_fd:
        with closing_fd(open_existing_dir(root_fd, "attempt-check")) as attempt_fd:
            assert read_process_state(attempt_fd) is None
            proc_path = attempt_dir / PROCESS_STATE_NAME
            for bad_proc in (
                b"{corrupt",
                b'{"version":2,"state":"stopped","pgid":null}',
                b'{"version":1,"state":"running","pgid":null}',
                b'{"version":1,"state":"running","pgid":0}',
                b'{"version":1,"state":"running","pgid":-10}',
                b'{"version":1,"state":"running","pgid":true}',
                b'{"version":1,"state":"starting","pgid":123}',
                b'{"version":1,"state":"stopped","pgid":123}',
                b'{"version":1,"state":"unknown","pgid":null}',
                b'{"version":1,"state":"stopped"}',
            ):
                _write_raw_control(proc_path, bad_proc)
                assert read_process_state(attempt_fd) is None


def test_publish_round_order_and_cleanup_on_failure(
    browser_root: Path, monkeypatch: pytest.MonkeyPatch
):
    round_id = uuid4().hex
    results_path = browser_root / RESULTS_DIR_NAME
    results_path.mkdir(mode=0o700)
    r_dir = results_path / round_dir_name(round_id)

    observed_during_write: dict[str, object] = {}
    real_write = retention.write_round_state

    def spy_write(round_fd: int, state: RoundState) -> None:
        observed_during_write["lock_exists"] = (r_dir / ROUND_LOCK_NAME).exists()
        observed_during_write["json_exists_before"] = (
            r_dir / ROUND_STATE_NAME
        ).exists()
        observed_during_write["contender_got_lock"] = (
            acquire_round_lock(round_fd) is not None
        )
        real_write(round_fd, state)

    monkeypatch.setattr(retention, "write_round_state", spy_write)
    with (
        closing_fd(open_browser_root(browser_root)) as root_fd,
        closing_fd(
            open_private_dir(root_fd, RESULTS_DIR_NAME, create=False)
        ) as results_fd,
    ):
        with publish_round(results_fd, round_id) as handle:
            assert observed_during_write == {
                "lock_exists": True,
                "json_exists_before": False,
                "contender_got_lock": False,
            }
            assert (r_dir / ROUND_STATE_NAME).exists()
            assert handle.state is not None
            assert handle.state.round_id == round_id

    # If publishing round.json fails, lock and fd must be released and directory remains unmarked.
    fail_id = uuid4().hex
    fail_dir = results_path / round_dir_name(fail_id)

    def fail_write(_round_fd: int, _state: RoundState) -> None:
        raise OSError(errno.ENOSPC, "Simulated disk full")

    monkeypatch.setattr(retention, "write_round_state", fail_write)
    with (
        closing_fd(open_browser_root(browser_root)) as root_fd,
        closing_fd(
            open_private_dir(root_fd, RESULTS_DIR_NAME, create=False)
        ) as results_fd,
    ):
        with pytest.raises(OSError) as exc_info:
            publish_round(results_fd, fail_id)
        assert exc_info.value.errno == errno.ENOSPC
        assert not (fail_dir / ROUND_STATE_NAME).exists()
        assert open_locked_round(results_fd, fail_dir.name) is None
        with closing_fd(open_existing_dir(results_fd, fail_dir.name)) as fail_fd:
            lock = acquire_round_lock(fail_fd)
            assert lock is not None
            lock.release()


def test_lock_stale_inode_does_not_unlink_replacement_and_closes_fd_once(
    browser_root: Path, monkeypatch: pytest.MonkeyPatch
):
    results_path = browser_root / RESULTS_DIR_NAME
    results_path.mkdir(mode=0o700)
    round_id = uuid4().hex
    r_dir = results_path / round_dir_name(round_id)

    closed_fds: list[int] = []
    real_close = os.close
    real_verify = retention.verify_same_entry
    replacement_info: dict[str, int] = {}

    def track_close(fd: int) -> None:
        closed_fds.append(fd)
        real_close(fd)

    def replace_lock_on_verify(parent_fd: int, name: str, fd: int) -> bool:
        if name == ROUND_LOCK_NAME:
            # Simulate lock file being replaced with a brand-new inode before verification.
            replacement = r_dir / "new-lock-inode"
            _create_lock_file(replacement)
            replacement.replace(r_dir / ROUND_LOCK_NAME)
            replacement_info["ino"] = (r_dir / ROUND_LOCK_NAME).lstat().st_ino
        return real_verify(parent_fd, name, fd)

    monkeypatch.setattr(retention.os, "close", track_close)
    monkeypatch.setattr(retention, "verify_same_entry", replace_lock_on_verify)

    with (
        closing_fd(open_browser_root(browser_root)) as root_fd,
        closing_fd(
            open_private_dir(root_fd, RESULTS_DIR_NAME, create=False)
        ) as results_fd,
    ):
        closed_fds.clear()
        with pytest.raises(OSError) as exc_info:
            publish_round(results_fd, round_id)
        assert exc_info.value.errno == errno.ESTALE
        # Every fd closed during failure teardown was closed at most once.
        assert len(closed_fds) == len(set(closed_fds))

    # The replacement inode at round.lock MUST NOT have been unlinked by old name!
    assert (r_dir / ROUND_LOCK_NAME).exists()
    assert (r_dir / ROUND_LOCK_NAME).lstat().st_ino == replacement_info["ino"]


def test_cleanup_paths_never_double_close_fds(
    browser_root: Path, monkeypatch: pytest.MonkeyPatch
):
    round_id = uuid4().hex
    with (
        closing_fd(open_browser_root(browser_root)) as root_fd,
        closing_fd(
            open_private_dir(root_fd, MAINTENANCE_DIR_NAME, create=True)
        ) as retention_fd,
        closing_fd(
            open_private_dir(root_fd, RESULTS_DIR_NAME, create=True)
        ) as results_fd,
    ):
        closed_fds: list[int] = []
        real_close = os.close

        def track_close(fd: int) -> None:
            closed_fds.append(fd)
            real_close(fd)

        monkeypatch.setattr(retention.os, "close", track_close)

        # Busy scan.lock returns None and closes the contended fd once.
        held_scan = acquire_scan_lock(retention_fd)
        assert held_scan is not None
        with held_scan:
            closed_fds.clear()
            assert acquire_scan_lock(retention_fd) is None
            assert len(closed_fds) == 1

        # Busy round.lock returns None from open_locked_round and closes each fd once.
        with publish_round(results_fd, round_id):
            closed_fds.clear()
            assert open_locked_round(results_fd, round_dir_name(round_id)) is None
            assert len(closed_fds) == len(set(closed_fds)) == 2

        # Corrupt round.json returns None from open_locked_round and closes each fd once.
        r_dir = browser_root / RESULTS_DIR_NAME / round_dir_name(round_id)
        _write_raw_control(r_dir / ROUND_STATE_NAME, b"{broken")
        closed_fds.clear()
        assert open_locked_round(results_fd, round_dir_name(round_id)) is None
        assert len(closed_fds) == len(set(closed_fds))


def test_symlinks_never_followed_for_locks_control_files_or_dirs(
    browser_root: Path, tmp_path: Path
):
    outside = tmp_path / "outside"
    outside.mkdir(mode=0o700)
    outside_lock = outside / "target.lock"
    _create_lock_file(outside_lock)

    round_id = uuid4().hex
    outside_round_json = outside / "target-round.json"
    _write_raw_control(
        outside_round_json,
        json.dumps(
            RoundState(round_id=round_id, finished_at=1_700_000_000).to_dict()
        ).encode(),
    )
    outside_scan_json = outside / "target-scan.json"
    _write_raw_control(
        outside_scan_json,
        json.dumps(ScanState(last_scan_finished_at=1_700_000_000).to_dict()).encode(),
    )
    outside_proc_json = outside / "target-process.json"
    _write_raw_control(
        outside_proc_json,
        json.dumps(ProcessState(state="stopped").to_dict()).encode(),
    )

    # 1. Symlinked browser root is rejected.
    sym_root = tmp_path / "sym-browser-root"
    sym_root.symlink_to(browser_root)
    with pytest.raises(OSError):
        open_browser_root(sym_root)

    with closing_fd(open_browser_root(browser_root)) as root_fd:
        # 2. Symlinked .retention directory is rejected.
        (browser_root / MAINTENANCE_DIR_NAME).symlink_to(outside)
        with pytest.raises(OSError):
            open_private_dir(root_fd, MAINTENANCE_DIR_NAME, create=True)
        (browser_root / MAINTENANCE_DIR_NAME).unlink()

        with closing_fd(
            open_private_dir(root_fd, MAINTENANCE_DIR_NAME, create=True)
        ) as retention_fd:
            # 3. Symlinked scan.lock (pointing to file AND dangling) is rejected.
            scan_lock_path = browser_root / MAINTENANCE_DIR_NAME / SCAN_LOCK_NAME
            scan_lock_path.symlink_to(outside_lock)
            with pytest.raises(OSError) as exc_info:
                acquire_scan_lock(retention_fd)
            assert exc_info.value.errno == errno.ELOOP
            scan_lock_path.unlink()

            scan_lock_path.symlink_to(outside / "dangling-target")
            with pytest.raises(OSError) as exc_info:
                acquire_scan_lock(retention_fd)
            assert exc_info.value.errno == errno.ELOOP
            assert not (outside / "dangling-target").exists()
            scan_lock_path.unlink()

            # 4. Symlinked scan.json is rejected on both read and write, target untouched.
            scan_json_path = browser_root / MAINTENANCE_DIR_NAME / SCAN_STATE_NAME
            scan_json_path.symlink_to(outside_scan_json)
            before_scan_bytes = outside_scan_json.read_bytes()
            with pytest.raises(OSError) as exc_info:
                read_scan_state(retention_fd)
            assert exc_info.value.errno == errno.ELOOP
            with pytest.raises(OSError) as exc_info:
                write_scan_state(
                    retention_fd, ScanState(last_scan_finished_at=1_800_000_000)
                )
            assert exc_info.value.errno == errno.ELOOP
            assert outside_scan_json.read_bytes() == before_scan_bytes
            scan_json_path.unlink()

        with closing_fd(
            open_private_dir(root_fd, RESULTS_DIR_NAME, create=True)
        ) as results_fd:
            results_path = browser_root / RESULTS_DIR_NAME

            # 5. Symlinked round.lock and round.json inside a real round directory.
            r_dir = results_path / round_dir_name(round_id)
            r_dir.mkdir(mode=0o700)
            (r_dir / ROUND_LOCK_NAME).symlink_to(outside_lock)
            with pytest.raises(OSError) as exc_info:
                open_locked_round(results_fd, r_dir.name)
            assert exc_info.value.errno == errno.ELOOP
            (r_dir / ROUND_LOCK_NAME).unlink()

            _create_lock_file(r_dir / ROUND_LOCK_NAME)
            (r_dir / ROUND_STATE_NAME).symlink_to(outside_round_json)
            before_round_bytes = outside_round_json.read_bytes()
            with pytest.raises(OSError) as exc_info:
                open_locked_round(results_fd, r_dir.name)
            assert exc_info.value.errno == errno.ELOOP
            with closing_fd(open_existing_dir(results_fd, r_dir.name)) as r_fd:
                with pytest.raises(OSError) as exc_info:
                    read_round_state(r_fd, expected_round_id=round_id)
                assert exc_info.value.errno == errno.ELOOP
                with pytest.raises(OSError) as exc_info:
                    write_round_state(
                        r_fd, RoundState(round_id=round_id, finished_at=1_800_000_000)
                    )
                assert exc_info.value.errno == errno.ELOOP
            assert outside_round_json.read_bytes() == before_round_bytes
            (r_dir / ROUND_STATE_NAME).unlink()

            # 6. Symlinked process.json is rejected on both read and write.
            attempt_dir = r_dir / "attempt-1"
            attempt_dir.mkdir(mode=0o700)
            (attempt_dir / PROCESS_STATE_NAME).symlink_to(outside_proc_json)
            before_proc_bytes = outside_proc_json.read_bytes()
            with (
                closing_fd(open_existing_dir(results_fd, r_dir.name)) as r_fd,
                closing_fd(open_existing_dir(r_fd, "attempt-1")) as a_fd,
            ):
                with pytest.raises(OSError) as exc_info:
                    read_process_state(a_fd)
                assert exc_info.value.errno == errno.ELOOP
                with pytest.raises(OSError) as exc_info:
                    write_process_state(a_fd, ProcessState(state="starting"))
                assert exc_info.value.errno == errno.ELOOP
            assert outside_proc_json.read_bytes() == before_proc_bytes


def test_rejects_bad_permissions_hardlinks_fifos_path_traversal_and_cross_mount(
    browser_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # Non-private browser root (0755) is rejected.
    loose_root = tmp_path / "loose-root"
    loose_root.mkdir(mode=0o755)
    loose_root.chmod(0o755)
    with pytest.raises(OSError):
        open_browser_root(loose_root)

    with closing_fd(open_browser_root(browser_root)) as root_fd:
        # Relative path traversal rejected.
        for bad_name in ("", ".", "..", "a/b", "../outside", "bad\x00name"):
            with pytest.raises(ValueError):
                open_private_dir(root_fd, bad_name)

        with closing_fd(
            open_private_dir(root_fd, MAINTENANCE_DIR_NAME, create=True)
        ) as retention_fd:
            # World-readable control file rejected.
            scan_path = browser_root / MAINTENANCE_DIR_NAME / SCAN_STATE_NAME
            _write_raw_control(
                scan_path,
                json.dumps(ScanState(last_scan_finished_at=100).to_dict()).encode(),
                mode=0o644,
            )
            with pytest.raises(OSError):
                read_scan_state(retention_fd)
            scan_path.unlink()

            # Hardlinked control file rejected.
            other = browser_root / "hardlink-src"
            _write_raw_control(
                other,
                json.dumps(ScanState(last_scan_finished_at=100).to_dict()).encode(),
                mode=0o600,
            )
            os.link(other, scan_path)
            with pytest.raises(OSError):
                read_scan_state(retention_fd)
            scan_path.unlink()
            other.unlink()

            # FIFO replacing lock or control file is rejected without blocking.
            fifo_lock = browser_root / MAINTENANCE_DIR_NAME / SCAN_LOCK_NAME
            os.mkfifo(fifo_lock, 0o600)
            with pytest.raises(OSError):
                acquire_scan_lock(retention_fd)
            fifo_lock.unlink()

            os.mkfifo(scan_path, 0o600)
            with pytest.raises(OSError):
                read_scan_state(retention_fd)
            scan_path.unlink()

        # Cross-mount child directory is rejected.
        (browser_root / "sub").mkdir(mode=0o700)
        monkeypatch.setattr(
            retention,
            "mount_identity",
            lambda fd: 1 if fd == root_fd else 2,
        )
        with pytest.raises(OSError) as exc_info:
            open_existing_dir(root_fd, "sub")
        assert exc_info.value.errno == errno.EXDEV


def test_verify_same_entry_detects_rename_replacement(browser_root: Path):
    with (
        closing_fd(open_browser_root(browser_root)) as root_fd,
        closing_fd(
            open_private_dir(root_fd, RESULTS_DIR_NAME, create=True)
        ) as results_fd,
    ):
        name = round_dir_name(uuid4().hex)
        first_dir = browser_root / RESULTS_DIR_NAME / name
        first_dir.mkdir(mode=0o700)
        with closing_fd(open_existing_dir(results_fd, name)) as fd:
            assert verify_same_entry(results_fd, name, fd)
            moved = browser_root / RESULTS_DIR_NAME / "moved-away"
            first_dir.rename(moved)
            assert not verify_same_entry(results_fd, name, fd)
            first_dir.mkdir(mode=0o700)
            assert not verify_same_entry(results_fd, name, fd)


def test_released_handles_and_last_error_validation(browser_root: Path):
    for bad_item in ("", "/abs/path", "../escape", "a/../b", "a//b", "bad\nline"):
        with pytest.raises(ValueError):
            LastErrorRecord(recorded_at=100, item=bad_item, errno=errno.EIO)
    for bad_errno in (0, -1, True):
        with pytest.raises(ValueError):
            LastErrorRecord(
                recorded_at=100, item=".retention/scan.json", errno=bad_errno
            )

    # Non-private .retention directory (0755) is rejected.
    (browser_root / MAINTENANCE_DIR_NAME).mkdir(mode=0o755)
    (browser_root / MAINTENANCE_DIR_NAME).chmod(0o755)
    with closing_fd(open_browser_root(browser_root)) as root_fd:
        with pytest.raises(OSError):
            open_private_dir(root_fd, MAINTENANCE_DIR_NAME, create=False)
        (browser_root / MAINTENANCE_DIR_NAME).chmod(0o700)

        with closing_fd(
            open_private_dir(root_fd, MAINTENANCE_DIR_NAME, create=False)
        ) as retention_fd:
            lock = acquire_scan_lock(retention_fd)
            assert lock is not None
            lock.release()
            with pytest.raises(ValueError):
                _ = lock.fd
            with pytest.raises(ValueError):
                with lock:
                    pass

        with closing_fd(
            open_private_dir(root_fd, RESULTS_DIR_NAME, create=True)
        ) as results_fd:
            rid = uuid4().hex
            handle = publish_round(results_fd, rid)
            handle.release()
            with pytest.raises(ValueError):
                _ = handle.round_fd
            with pytest.raises(ValueError):
                with handle:
                    pass
