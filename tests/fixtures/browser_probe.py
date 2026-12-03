"""Deterministic host test command for the CLI/MCP wire fixture."""

import os
import sys
import time
from pathlib import Path
from zipfile import ZipFile

state = Path("page-state").read_text()
print(f"{tuple(sys.argv[1:])!r}\n{state}", flush=True)
if Path("block").exists():
    print("attempt active", flush=True)
    time.sleep(120)
with ZipFile(
    Path(os.environ["DRY_WORKER_BROWSER_ARTIFACTS"]) / "trace.zip", "w"
) as trace:
    trace.writestr("test.trace", state)
sys.exit(0 if state == "ready" else 41)
