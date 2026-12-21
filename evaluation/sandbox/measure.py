"""Time only the fixture command inside the sandbox."""

import json
import subprocess
import sys
import time
from pathlib import Path

payload = sys.stdin.buffer.read()
start = time.monotonic_ns()
result = subprocess.run(
    sys.argv[1:], input=payload, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
)
elapsed = time.monotonic_ns() - start
if result.returncode:
    raise SystemExit(result.returncode)
print(
    json.dumps(
        {
            "reply": json.loads(result.stdout),
            "elapsed_ns": elapsed,
            "container_id": Path("/etc/hostname").read_text().strip(),
        }
    )
)
