"""Subprocess lock-contention and interrupted-publish tests for TASK-001 storage."""

from __future__ import annotations

import json
import os
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import pytest

from drydock_agents.core.browser.retention import (
    PROCESS_STATE_NAME,
    ROUND_LOCK_NAME,
    ROUND_STATE_NAME,
    SCAN_STATE_NAME,
    ProcessState,
    RoundState,
    ScanState,
    acquire_scan_lock,
    closing_fd,
    open_browser_root,
    open_existing_dir,
    open_locked_round,
    open_private_dir,
    publish_round,
    read_round_state,
    read_scan_state,
    round_dir_name,
    write_scan_state,
)


RETENTION_FIXTURES = Path(__file__).parents[1] / "fixtures" / "retention"


def _make_browser_root(tmp_path: Path) -> Path:
    root = tmp_path / "account" / ".drydock-agents" / "browser"
    root.parent.parent.mkdir(mode=0o700)
    root.parent.mkdir(mode=0o700)
    root.mkdir(mode=0o700)
    return root.resolve()


def _wait_until(predicate, *, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("Timed out waiting for condition")


@pytest.mark.parametrize("kind", ["scan", "round"])
def test_lock_contention_and_release_after_holder_dies(tmp_path: Path, kind: str):
    root = _make_browser_root(tmp_path)
    target = "scan"
    if kind == "round":
        round_id = uuid4().hex
        with (
            closing_fd(open_browser_root(root)) as root_fd,
            closing_fd(open_private_dir(root_fd, "results", create=True)) as results_fd,
            publish_round(results_fd, round_id),
        ):
            target = round_dir_name(round_id)
    marker = tmp_path / "child-info.json"
    holder = subprocess.Popen(
        [
            sys.executable,
            str(RETENTION_FIXTURES / "lock_holder.py"),
            str(root),
            str(marker),
            target,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    child_pid: int | None = None
    try:
        _wait_until(lambda: marker.exists() and marker.stat().st_size > 0)
        info = json.loads(marker.read_text())
        child_pid = info["child_pid"]

        directory = ".retention" if kind == "scan" else "results"
        with (
            closing_fd(open_browser_root(root)) as root_fd,
            closing_fd(open_private_dir(root_fd, directory)) as directory_fd,
        ):
            if kind == "scan":
                assert acquire_scan_lock(directory_fd) is None
            else:
                assert open_locked_round(directory_fd, target) is None
            holder.kill()
            assert holder.wait(timeout=10) == -signal.SIGKILL
            os.kill(child_pid, 0)  # Live exec child did not inherit the lock.
            if kind == "scan":
                lock = acquire_scan_lock(directory_fd)
                assert lock is not None
                with lock:
                    assert lock.ino == info["ino"]
            else:
                handle = open_locked_round(directory_fd, target)
                assert handle is not None
                with handle:
                    assert handle.lock.ino == info["ino"]
    finally:
        if holder.poll() is None:
            holder.kill()
            holder.wait(timeout=5)
        if child_pid is not None:
            try:
                os.kill(child_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_sigkill_before_replace_preserves_previous_complete_state(tmp_path: Path):
    root = _make_browser_root(tmp_path)
    round_id = uuid4().hex

    with closing_fd(open_browser_root(root)) as root_fd:
        with closing_fd(
            open_private_dir(root_fd, ".retention", create=True)
        ) as retention_fd:
            write_scan_state(
                retention_fd, ScanState(last_scan_finished_at=1_796_900_111)
            )
        with closing_fd(
            open_private_dir(root_fd, "results", create=True)
        ) as results_fd:
            with publish_round(results_fd, round_id) as handle:
                handle.write_attempt_state(
                    1, ProcessState(state="starting"), create_dir=True
                )

    for kind in ("scan", "round_update", "process_update"):
        marker = tmp_path / f"marker-{kind}"
        killed = subprocess.run(
            [
                sys.executable,
                str(RETENTION_FIXTURES / "interrupt_replace.py"),
                str(root),
                str(marker),
                kind,
                round_id,
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert marker.exists()
        assert killed.returncode == -signal.SIGKILL

    with closing_fd(open_browser_root(root)) as root_fd:
        with closing_fd(
            open_private_dir(root_fd, ".retention", create=False)
        ) as retention_fd:
            assert read_scan_state(retention_fd) == ScanState(
                last_scan_finished_at=1_796_900_111
            )
            assert (
                stat.S_IMODE((root / ".retention" / SCAN_STATE_NAME).lstat().st_mode)
                == 0o600
            )
        with closing_fd(
            open_private_dir(root_fd, "results", create=False)
        ) as results_fd:
            opened_reader = open_locked_round(results_fd, round_dir_name(round_id))
            assert opened_reader is not None
            with opened_reader as reader:
                assert reader.state == RoundState(
                    round_id=round_id,
                    finished_at=None,
                    abandoned_observed_at=None,
                )
                assert reader.read_attempt_state(1) == ProcessState(state="starting")
                assert (
                    stat.S_IMODE(
                        (root / "results" / round_dir_name(round_id) / ROUND_STATE_NAME)
                        .lstat()
                        .st_mode
                    )
                    == 0o600
                )
                assert (
                    stat.S_IMODE(
                        (
                            root
                            / "results"
                            / round_dir_name(round_id)
                            / "attempt-1"
                            / PROCESS_STATE_NAME
                        )
                        .lstat()
                        .st_mode
                    )
                    == 0o600
                )


def test_sigkill_before_initial_round_publish_leaves_unmarked_non_candidate(
    tmp_path: Path,
):
    root = _make_browser_root(tmp_path)
    unborn_id = uuid4().hex
    marker = tmp_path / "marker-publish"

    killed = subprocess.run(
        [
            sys.executable,
            str(RETENTION_FIXTURES / "interrupt_replace.py"),
            str(root),
            str(marker),
            "round_publish",
            unborn_id,
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert marker.exists()
    assert killed.returncode == -signal.SIGKILL

    r_dir = root / "results" / round_dir_name(unborn_id)
    assert (r_dir / ROUND_LOCK_NAME).exists()
    assert not (r_dir / ROUND_STATE_NAME).exists()

    with (
        closing_fd(open_browser_root(root)) as root_fd,
        closing_fd(open_private_dir(root_fd, "results", create=False)) as results_fd,
    ):
        assert open_locked_round(results_fd, r_dir.name) is None
        with closing_fd(open_existing_dir(results_fd, r_dir.name)) as r_fd:
            assert read_round_state(r_fd, expected_round_id=unborn_id) is None
