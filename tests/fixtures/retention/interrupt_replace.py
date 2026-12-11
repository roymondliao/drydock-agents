import os
import signal
import sys
from pathlib import Path
from unittest.mock import patch

from drydock_agents.core.browser.retention import (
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


patch.object(os, "replace", abort_before_replace).start()

with closing_fd(open_browser_root(root)) as root_fd:
    if kind == "scan":
        with closing_fd(
            open_private_dir(root_fd, ".retention", create=True)
        ) as retention_fd:
            write_scan_state(
                retention_fd, ScanState(last_scan_finished_at=9_999_999_999)
            )
    elif kind == "round_update":
        with (
            closing_fd(
                open_private_dir(root_fd, "results", create=False)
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
                open_private_dir(root_fd, "results", create=False)
            ) as results_fd,
            closing_fd(
                open_existing_dir(results_fd, round_dir_name(round_id))
            ) as round_fd,
            closing_fd(open_existing_dir(round_fd, "attempt-1")) as attempt_fd,
        ):
            write_process_state(attempt_fd, ProcessState(state="running", pgid=54321))
    elif kind == "round_publish":
        with closing_fd(
            open_private_dir(root_fd, "results", create=True)
        ) as results_fd:
            publish_round(results_fd, round_id)
