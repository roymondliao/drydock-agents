import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

if sys.argv[1:] == ["--version"]:
    if os.environ.get("FIXTURE_UNKNOWN_VERSION"):
        sys.exit(1)
    print("2.1.332 (Fixture)")
    sys.exit()

if sys.argv[1:] == ["grandchild"]:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    print(os.getpid(), flush=True)
    time.sleep(3600)
    sys.exit()

assert not list(Path.cwd().iterdir())
assert os.environ["DRY_WORKER_DEPTH"] == "1"
prompt = sys.stdin.buffer.read().decode("utf-8")
Path("received.txt").write_bytes(prompt.encode("utf-8"))
if expected_profile := os.environ.get("FIXTURE_EXPECT_NATIVE_PROFILE"):
    assert os.environ["CLAUDE_CONFIG_DIR"] == expected_profile
if termination := os.environ.get("FIXTURE_SIGKILL_OUTPUT"):
    with Path(os.environ["FIXTURE_LAUNCH_LOG"]).open("a", encoding="utf-8") as log:
        log.write("started\n")
    print("fixture stderr", file=sys.stderr, flush=True)
    if termination == "truncated":
        print('{"type":"result","result":"片段', end="", flush=True)
    elif termination == "complete":
        print(
            json.dumps(
                {
                    "type": "result",
                    "subtype": "error_during_execution",
                    "session_id": "fixture-partial-session",
                    "result": "部分回答\n",
                    "errors": ["fixture native failure"],
                },
                ensure_ascii=False,
            ),
            flush=True,
        )
    os.kill(os.getpid(), signal.SIGKILL)
if failure := os.environ.get("FIXTURE_NATIVE_FAILURE"):
    print(
        json.dumps(
            {"type": "result", "subtype": "error_during_execution", "errors": [failure]}
        )
    )
    sys.exit(1)
if os.environ.get("FIXTURE_CHILD"):
    print("fixture started child", file=sys.stderr, flush=True)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    child = subprocess.Popen(
        [sys.executable, __file__, "grandchild"], stdout=subprocess.PIPE
    )
    assert child.stdout is not None
    Path("child.pid").write_bytes(child.stdout.readline())
    child.wait()

time.sleep(float(os.environ.get("FIXTURE_DELAY", "0")))
print(
    json.dumps(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "permission_denials": [
                {"tool_name": "WebFetch", "tool_input": {"url": "fixture-private"}},
                {
                    "tool_name": "Bash",
                    "tool_use_id": "call-2",
                    "tool_input": {
                        "command": "mkdir -p /tmp/docs && cd /tmp/docs && curl -o page.md https://example.com/page.md"
                    },
                },
                {
                    "tool_name": "Bash",
                    "tool_input": {"command": "pwd"},
                    "reason": "Fixture policy denied Bash.",
                },
            ]
            if os.environ.get("FIXTURE_PERMISSION_DENIAL")
            else [],
            "session_id": "fixture-session",
            "result": "第一段 🌱\n\n" + prompt + "\n第二段　再見。\n",
            "usage": {"input_tokens": 11, "output_tokens": 22},
        },
        ensure_ascii=False,
    )
)
