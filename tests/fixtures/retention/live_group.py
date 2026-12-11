import json
import os
import subprocess
import sys
import time
from pathlib import Path


def write_artifacts(log: Path, stop: Path) -> None:
    while not stop.exists():
        with log.open("a", encoding="utf-8") as stream:
            stream.write("tick\n")
        time.sleep(0.05)


def run_group(info_path: Path, stop_path: Path) -> None:
    artifacts = Path(os.environ["DRY_WORKER_BROWSER_ARTIFACTS"])
    live_log = artifacts / "live.log"
    child = subprocess.Popen(
        [sys.executable, __file__, "write", str(live_log), str(stop_path)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    info_path.write_text(
        json.dumps(
            {
                "leader_pid": os.getpid(),
                "child_pid": child.pid,
                "pgid": os.getpgrp(),
                "artifacts": str(artifacts),
                "live_log": str(live_log),
            }
        )
    )
    child.wait()


if __name__ == "__main__":
    if sys.argv[1] == "write":
        write_artifacts(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        run_group(Path(sys.argv[1]), Path(sys.argv[2]))
