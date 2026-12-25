"""Time only the fixture command inside the sandbox."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

payload = sys.stdin.buffer.read()
args = sys.argv[1:]
fmt = "json"
fixture = args[0] == "--fixture"
if fixture:
    fmt = args[1]
    args = args[2:]
    os.environ["PATH"] = "/home/agent/fixture-bin:/usr/bin:/bin"
    if args[0] == "dry-worker":
        args[0] = "/opt/drydock-eval/bin/dry-worker"
    else:
        args[0] = "/home/agent/fixture-bin/" + args[0]
start = time.monotonic_ns()
result = subprocess.run(
    args, input=payload, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
)
elapsed = time.monotonic_ns() - start
if result.returncode:
    raise SystemExit(result.returncode)
print(
    json.dumps(
        {
            "reply": json.loads(
                result.stdout.splitlines()[-1] if fmt == "jsonl" else result.stdout
            ),
            "elapsed_ns": elapsed,
            **(
                {}
                if fixture
                else {"container_id": Path("/etc/hostname").read_text().strip()}
            ),
        }
    )
)
