"""Hold a real retention lock across exec until the test terminates this process."""

import json
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path

from drydock_agents.core.browser.retention import (
    acquire_scan_lock,
    closing_fd,
    open_browser_root,
    open_locked_round,
    open_private_dir,
)

root, marker = map(Path, sys.argv[1:3])
target = sys.argv[3]
with ExitStack() as resources:
    root_fd = resources.enter_context(closing_fd(open_browser_root(root)))
    if target == "scan":
        directory = resources.enter_context(
            closing_fd(open_private_dir(root_fd, ".retention", create=True))
        )
        lock = acquire_scan_lock(directory)
        assert lock is not None
        resources.enter_context(lock)
        inode = lock.ino
    else:
        directory = resources.enter_context(
            closing_fd(open_private_dir(root_fd, "results"))
        )
        handle = open_locked_round(directory, target)
        assert handle is not None
        resources.enter_context(handle)
        inode = handle.lock.ino
    child = subprocess.Popen(["/bin/sleep", "60"], close_fds=False)
    pending = marker.with_suffix(".tmp")
    pending.write_text(json.dumps({"child_pid": child.pid, "ino": inode}))
    pending.replace(marker)
    time.sleep(60)
