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

resume = "--resume" in sys.argv
session_id = (
    "33696e60-5377-433e-b659-b382988fe012"
    if os.environ.get("FIXTURE_SESSION_CONTINUATION")
    else "fixture-session"
)
prompt = sys.stdin.buffer.read().decode("utf-8")
response = "第一段 🌱\n\n" + prompt + "\n第二段　再見。\n"
if resume:
    if launch_log := os.environ.get("FIXTURE_RESUME_LAUNCH_LOG"):
        with Path(launch_log).open("a", encoding="utf-8") as log:
            log.write("resume\n")
    provided = sys.argv[sys.argv.index("--resume") + 1]
    if provided != session_id:
        print(f"No conversation found with session ID: {provided}", file=sys.stderr)
        sys.exit(1)
    original = Path("received.txt").read_bytes().decode("utf-8")
    response = original + "\n追問：" + prompt
    if os.environ.get("FIXTURE_CAPTURE_RESUME"):
        Path("resume-argv.json").write_text(json.dumps(sys.argv[1:]))
    if os.environ.get("FIXTURE_MISMATCH"):
        session_id = "626ad25f-c5a4-4b24-9df9-b973bf68143e"
    if os.environ.get("FIXTURE_MISSING_SESSION"):
        session_id = None
else:
    assert not list(Path.cwd().iterdir())
    Path("received.txt").write_bytes(prompt.encode("utf-8"))
assert os.environ["DRY_WORKER_DEPTH"] == "1"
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
            "session_id": session_id,
            "result": response,
            "usage": {"input_tokens": 11, "output_tokens": 22},
        },
        ensure_ascii=False,
    )
)
