#!/usr/bin/env python3
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

if sys.argv[1:] == ["--version"]:
    print("2.1.332 (Fixture)")
    sys.exit(0)

raw = sys.stdin.read()
launcher = os.environ.get("FIXTURE_BROWSER_LAUNCHER")
if launcher is None and (root := os.environ.get("RETENTION_BROWSER_ROOT")):
    prompt = json.loads(raw)["task"]
    for channel in re.findall(r"channel-[0-9a-f]{32}", prompt):
        candidate = str(Path(root) / channel / "request.sh")
        if shlex.join(["/bin/sh", candidate]) in prompt.splitlines():
            launcher = candidate
            break
if launcher:
    subprocess.run(["/bin/sh", launcher], check=True, capture_output=True, timeout=30)
if wait_for := os.environ.get("ACCEPTANCE_WAIT_BEFORE_WORKER_DONE"):
    gate = Path(wait_for)
    deadline = time.monotonic() + 15
    while not gate.exists() and time.monotonic() < deadline:
        time.sleep(0.005)
if done_marker := os.environ.get("ACCEPTANCE_WORKER_DONE"):
    Path(done_marker).write_text(f"{os.getpid()}\n")
payload = {
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "permission_denials": [],
    "session_id": "7bd743e7-c4a3-425c-9d0d-87cf5f6737a0",
    "result": "acceptance ok",
    "structured_output": {"answer": "acceptance ok", "artifacts": []},
}
print(json.dumps(payload), flush=True)
