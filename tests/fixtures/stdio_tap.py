"""Capture the handshake and forward real Codex MCP STDIO unchanged."""

import json
import subprocess
import sys
import threading
from pathlib import Path

trace = Path(sys.argv[1])
command = sys.argv[2:]
child = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
child_stdin, child_stdout = child.stdin, child.stdout
assert child_stdin is not None and child_stdout is not None
initializers = set()


def record(direction, line):
    message = json.loads(line)
    if direction == "request" and message.get("method") in {
        "initialize",
        "server/discover",
    }:
        initializers.add(message["id"])
    elif (
        direction == "request"
        and message.get("method") != "server/discover"
        or direction == "response"
        and message.get("id") not in initializers
    ):
        return
    with trace.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"direction": direction, "message": message}) + "\n")


def forward_requests(pipe=child_stdin):
    try:
        for line in sys.stdin.buffer:
            record("request", line)
            pipe.write(line)
            pipe.flush()
    except BrokenPipeError:
        pass
    finally:
        pipe.close()


requests = threading.Thread(target=forward_requests, daemon=True)
requests.start()
try:
    for line in child_stdout:
        record("response", line)
        sys.stdout.buffer.write(line)
        sys.stdout.buffer.flush()
finally:
    sys.exit(child.wait())
