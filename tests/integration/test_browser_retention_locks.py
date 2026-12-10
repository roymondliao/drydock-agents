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

from drydock_agents.core.browser.retention import (
    MAINTENANCE_DIR_NAME,
    PROCESS_STATE_NAME,
    RESULTS_DIR_NAME,
    ROUND_LOCK_NAME,
    ROUND_STATE_NAME,
    SCAN_LOCK_NAME,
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

_LOCK_CONTENDER_SCRIPT = """
import json
import sys
import time
from pathlib import Path

from drydock_agents.core.browser.retention import (
    MAINTENANCE_DIR_NAME,
    RESULTS_DIR_NAME,
    acquire_scan_lock,
    closing_fd,
    open_browser_root,
    open_locked_round,
    open_private_dir,
)

root = Path(sys.argv[1])
barrier = Path(sys.argv[2])
worker_id = sys.argv[3]
mode = sys.argv[4]
target = sys.argv[5]

(barrier / f"ready-{worker_id}").touch()
deadline = time.monotonic() + 10
while not (barrier / "go").exists() and time.monotonic() < deadline:
    time.sleep(0.01)

with closing_fd(open_browser_root(root)) as root_fd:
    if mode == "scan":
        with closing_fd(
            open_private_dir(root_fd, MAINTENANCE_DIR_NAME, create=True)
        ) as retention_fd:
            lock = acquire_scan_lock(retention_fd)
            if lock is None:
                print(json.dumps({"worker": worker_id, "acquired": False}), flush=True)
                sys.exit(0)
            try:
                (barrier / f"acquired-{worker_id}").touch()
                print(
                    json.dumps({"worker": worker_id, "acquired": True, "ino": lock.ino}),
                    flush=True,
                )
                while not (barrier / "release").exists():
                    time.sleep(0.02)
            finally:
                lock.release()
    else:
        with closing_fd(
            open_private_dir(root_fd, RESULTS_DIR_NAME, create=False)
        ) as results_fd:
            handle = open_locked_round(results_fd, target)
            if handle is None:
                print(json.dumps({"worker": worker_id, "acquired": False}), flush=True)
                sys.exit(0)
            try:
                (barrier / f"acquired-{worker_id}").touch()
                print(
                    json.dumps(
                        {"worker": worker_id, "acquired": True, "ino": handle.lock.ino}
                    ),
                    flush=True,
                )
                while not (barrier / "release").exists():
                    time.sleep(0.02)
            finally:
                handle.release()
"""

_HOLDER_WITH_CHILD_SCRIPT = """
import json
import subprocess
import sys
import time
from pathlib import Path

from drydock_agents.core.browser.retention import (
    MAINTENANCE_DIR_NAME,
    acquire_scan_lock,
    closing_fd,
    open_browser_root,
    open_private_dir,
)

root = Path(sys.argv[1])
marker = Path(sys.argv[2])

with (
    closing_fd(open_browser_root(root)) as root_fd,
    closing_fd(
        open_private_dir(root_fd, MAINTENANCE_DIR_NAME, create=True)
    ) as retention_fd,
):
    lock = acquire_scan_lock(retention_fd)
    assert lock is not None
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        close_fds=False,
    )
    marker.write_text(json.dumps({"child_pid": child.pid, "ino": lock.ino}))
    while True:
        time.sleep(0.1)
"""

_INTERRUPT_BEFORE_REPLACE_SCRIPT = """
import os
import signal
import sys
from pathlib import Path

from drydock_agents.core.browser.retention import (
    MAINTENANCE_DIR_NAME,
    RESULTS_DIR_NAME,
    ProcessState,
    RoundState,
    ScanState,
    closing_fd,
    open_browser_root,
    open_existing_dir,
    open_private_dir,
    publish_round,
    round_dir_name,
    write_process_state,
    write_round_state,
    write_scan_state,
)

root = Path(sys.argv[1])
marker = Path(sys.argv[2])
kind = sys.argv[3]
round_id = sys.argv[4]

def abort_before_replace(*_args, **_kwargs):
    marker.touch()
    os.kill(os.getpid(), signal.SIGKILL)

os.replace = abort_before_replace

with closing_fd(open_browser_root(root)) as root_fd:
    if kind == "scan":
        with closing_fd(
            open_private_dir(root_fd, MAINTENANCE_DIR_NAME, create=True)
        ) as retention_fd:
            write_scan_state(retention_fd, ScanState(last_scan_finished_at=9_999_999_999))
    elif kind == "round_update":
        with (
            closing_fd(
                open_private_dir(root_fd, RESULTS_DIR_NAME, create=False)
            ) as results_fd,
            closing_fd(
                open_existing_dir(results_fd, round_dir_name(round_id))
            ) as round_fd,
        ):
            write_round_state(
                round_fd,
                RoundState(round_id=round_id, finished_at=9_999_999_999),
            )
    elif kind == "process_update":
        with (
            closing_fd(
                open_private_dir(root_fd, RESULTS_DIR_NAME, create=False)
            ) as results_fd,
            closing_fd(
                open_existing_dir(results_fd, round_dir_name(round_id))
            ) as round_fd,
            closing_fd(open_existing_dir(round_fd, "attempt-1")) as attempt_fd,
        ):
            write_process_state(attempt_fd, ProcessState(state="running", pgid=54321))
    elif kind == "round_publish":
        with closing_fd(
            open_private_dir(root_fd, RESULTS_DIR_NAME, create=True)
        ) as results_fd:
            publish_round(results_fd, round_id)
"""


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


def test_two_subprocesses_compete_for_scan_lock_and_sigkill_releases_it(tmp_path: Path):
    root = _make_browser_root(tmp_path)
    barrier = tmp_path / "barrier"
    barrier.mkdir()

    procs = [
        subprocess.Popen(
            [
                sys.executable,
                "-c",
                _LOCK_CONTENDER_SCRIPT,
                str(root),
                str(barrier),
                wid,
                "scan",
                "",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for wid in ("1", "2")
    ]
    try:
        _wait_until(
            lambda: (barrier / "ready-1").exists() and (barrier / "ready-2").exists()
        )
        (barrier / "go").touch()

        _wait_until(
            lambda: (
                (barrier / "acquired-1").exists() or (barrier / "acquired-2").exists()
            )
        )

        winner_idx = 0 if (barrier / "acquired-1").exists() else 1
        loser_idx = 1 - winner_idx
        winner = procs[winner_idx]
        loser = procs[loser_idx]

        loser_out, loser_err = loser.communicate(timeout=10)
        assert loser.returncode == 0, loser_err
        assert json.loads(loser_out)["acquired"] is False
        assert winner.poll() is None

        with (
            closing_fd(open_browser_root(root)) as root_fd,
            closing_fd(
                open_private_dir(root_fd, MAINTENANCE_DIR_NAME, create=False)
            ) as retention_fd,
        ):
            assert acquire_scan_lock(retention_fd) is None

        winner.kill()
        winner_out, _ = winner.communicate(timeout=10)
        assert winner.returncode == -signal.SIGKILL
        winner_info = json.loads(winner_out)
        assert winner_info["acquired"] is True

        with (
            closing_fd(open_browser_root(root)) as root_fd,
            closing_fd(
                open_private_dir(root_fd, MAINTENANCE_DIR_NAME, create=False)
            ) as retention_fd,
        ):
            reacquired = acquire_scan_lock(retention_fd)
            assert reacquired is not None
            try:
                assert reacquired.ino == winner_info["ino"]
                assert (
                    stat.S_IMODE(
                        (root / MAINTENANCE_DIR_NAME / SCAN_LOCK_NAME).lstat().st_mode
                    )
                    == 0o600
                )
            finally:
                reacquired.release()
    finally:
        for proc in procs:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)


def test_two_subprocesses_compete_for_round_lock_and_sigkill_releases_it(
    tmp_path: Path,
):
    root = _make_browser_root(tmp_path)
    barrier = tmp_path / "barrier"
    barrier.mkdir()
    round_id = uuid4().hex
    r_name = round_dir_name(round_id)

    with (
        closing_fd(open_browser_root(root)) as root_fd,
        closing_fd(
            open_private_dir(root_fd, RESULTS_DIR_NAME, create=True)
        ) as results_fd,
        publish_round(results_fd, round_id) as handle,
    ):
        handle.mark_finished(1_796_900_000)
        lock_ino = handle.lock.ino

    procs = [
        subprocess.Popen(
            [
                sys.executable,
                "-c",
                _LOCK_CONTENDER_SCRIPT,
                str(root),
                str(barrier),
                wid,
                "round",
                r_name,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for wid in ("1", "2")
    ]
    try:
        _wait_until(
            lambda: (barrier / "ready-1").exists() and (barrier / "ready-2").exists()
        )
        (barrier / "go").touch()
        _wait_until(
            lambda: (
                (barrier / "acquired-1").exists() or (barrier / "acquired-2").exists()
            )
        )

        winner_idx = 0 if (barrier / "acquired-1").exists() else 1
        loser_idx = 1 - winner_idx
        winner = procs[winner_idx]
        loser = procs[loser_idx]

        loser_out, loser_err = loser.communicate(timeout=10)
        assert loser.returncode == 0, loser_err
        assert json.loads(loser_out)["acquired"] is False
        assert winner.poll() is None

        winner.kill()
        winner_out, _ = winner.communicate(timeout=10)
        assert winner.returncode == -signal.SIGKILL
        assert json.loads(winner_out) == {
            "worker": str(winner_idx + 1),
            "acquired": True,
            "ino": lock_ino,
        }

        with (
            closing_fd(open_browser_root(root)) as root_fd,
            closing_fd(
                open_private_dir(root_fd, RESULTS_DIR_NAME, create=False)
            ) as results_fd,
        ):
            reacquired = open_locked_round(results_fd, r_name)
            assert reacquired is not None
            try:
                assert reacquired.lock.ino == lock_ino
                assert reacquired.state == RoundState(
                    round_id=round_id, finished_at=1_796_900_000
                )
            finally:
                reacquired.release()
    finally:
        for proc in procs:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)


def test_lock_fd_is_non_inheritable_across_exec_even_with_close_fds_false(
    tmp_path: Path,
):
    root = _make_browser_root(tmp_path)
    marker = tmp_path / "child-info.json"
    holder = subprocess.Popen(
        [sys.executable, "-c", _HOLDER_WITH_CHILD_SCRIPT, str(root), str(marker)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    child_pid: int | None = None
    try:
        _wait_until(lambda: marker.exists() and marker.stat().st_size > 0)
        info = json.loads(marker.read_text())
        child_pid = info["child_pid"]

        holder.kill()
        holder.wait(timeout=10)

        os.kill(child_pid, 0)

        with (
            closing_fd(open_browser_root(root)) as root_fd,
            closing_fd(
                open_private_dir(root_fd, MAINTENANCE_DIR_NAME, create=False)
            ) as retention_fd,
        ):
            lock = acquire_scan_lock(retention_fd)
            assert lock is not None
            try:
                assert lock.ino == info["ino"]
            finally:
                lock.release()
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
            open_private_dir(root_fd, MAINTENANCE_DIR_NAME, create=True)
        ) as retention_fd:
            write_scan_state(
                retention_fd, ScanState(last_scan_finished_at=1_796_900_111)
            )
        with closing_fd(
            open_private_dir(root_fd, RESULTS_DIR_NAME, create=True)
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
                "-c",
                _INTERRUPT_BEFORE_REPLACE_SCRIPT,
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
            open_private_dir(root_fd, MAINTENANCE_DIR_NAME, create=False)
        ) as retention_fd:
            assert read_scan_state(retention_fd) == ScanState(
                last_scan_finished_at=1_796_900_111
            )
            assert (
                stat.S_IMODE(
                    (root / MAINTENANCE_DIR_NAME / SCAN_STATE_NAME).lstat().st_mode
                )
                == 0o600
            )
        with closing_fd(
            open_private_dir(root_fd, RESULTS_DIR_NAME, create=False)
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
                        (
                            root
                            / RESULTS_DIR_NAME
                            / round_dir_name(round_id)
                            / ROUND_STATE_NAME
                        )
                        .lstat()
                        .st_mode
                    )
                    == 0o600
                )
                assert (
                    stat.S_IMODE(
                        (
                            root
                            / RESULTS_DIR_NAME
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
            "-c",
            _INTERRUPT_BEFORE_REPLACE_SCRIPT,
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

    r_dir = root / RESULTS_DIR_NAME / round_dir_name(unborn_id)
    assert (r_dir / ROUND_LOCK_NAME).exists()
    assert not (r_dir / ROUND_STATE_NAME).exists()

    with (
        closing_fd(open_browser_root(root)) as root_fd,
        closing_fd(
            open_private_dir(root_fd, RESULTS_DIR_NAME, create=False)
        ) as results_fd,
    ):
        assert open_locked_round(results_fd, r_dir.name) is None
        with closing_fd(open_existing_dir(results_fd, r_dir.name)) as r_fd:
            assert read_round_state(r_fd, expected_round_id=unborn_id) is None
