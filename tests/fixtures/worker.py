import json
import os
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

if sys.argv[1:] == ["--version"]:
    if os.environ.get("FIXTURE_UNKNOWN_VERSION"):
        sys.exit(1)
    print("2.1.332 (Fixture)")
    sys.exit()

if sys.argv[1:] == ["auth", "status", "--json"]:
    logged_in = not os.environ.get("FIXTURE_CLAUDE_NO_AUTH")
    print(json.dumps({"loggedIn": logged_in}))
    sys.exit(0 if logged_in else 1)

if sys.argv[1:] == ["grandchild"]:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    print(os.getpid(), flush=True)
    time.sleep(3600)
    sys.exit()

if launch_log := os.environ.get("FIXTURE_LAUNCH_LOG"):
    with Path(launch_log).open("a", encoding="utf-8") as log:
        log.write("started\n")

resume = "--resume" in sys.argv
session_id = (
    "33696e60-5377-433e-b659-b382988fe012"
    if os.environ.get("FIXTURE_SESSION_CONTINUATION")
    else "7bd743e7-c4a3-425c-9d0d-87cf5f6737a0"
)
request = sys.stdin.buffer.read()
prompt = json.loads(request)["task"]
schema = json.loads(sys.argv[sys.argv.index("--json-schema") + 1])
assert (
    schema["required"] == ["answer", "artifacts"]
    and schema["additionalProperties"] is False
)
if wire_log := os.environ.get("FIXTURE_WORKER_REQUEST"):
    with Path(wire_log).open("ab") as log:
        log.write(request + b"\n")
if argv_log := os.environ.get("FIXTURE_WORKER_ARGV"):
    with Path(argv_log).open("a", encoding="utf-8") as log:
        log.write(
            json.dumps(
                {
                    "argv": sys.argv[1:],
                    "cwd": str(Path.cwd()),
                    "tmpdir": os.environ.get("TMPDIR"),
                }
            )
            + "\n"
        )
recovery_setting = os.environ.get("FIXTURE_RECOVERY_DIR")
recovery_dir = Path(recovery_setting) if recovery_setting else None
if recovery_dir is not None:
    with (recovery_dir / "launches").open("a", encoding="utf-8") as launches:
        launches.write(prompt + "\n")
    session_file = Path("fixture-session")
    if resume:
        session_id = session_file.read_text() if session_file.exists() else None
    else:
        session_id = str(uuid4())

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
if launcher := os.environ.get("FIXTURE_BROWSER_LAUNCHER"):
    instruction = prompt.split("\n\nRun the required browser test with ", 1)[1]
    invocation = shlex.split(instruction.splitlines()[1])
    assert invocation == ["/bin/sh", launcher]
    for action in json.loads(os.environ.get("FIXTURE_BROWSER_ACTIONS", "[]")):
        if action == "fix":
            project = Path(os.environ["FIXTURE_BROWSER_PROJECT"])
            (project / "page-state").write_text("ready")
        elif action == "fix-html":
            project = Path(os.environ["FIXTURE_BROWSER_PROJECT"])
            page = project / "index.html"
            page.write_text(page.read_text().replace("Login broken", "Login ready"))
        elif action == "block":
            project = Path(os.environ["FIXTURE_BROWSER_PROJECT"])
            (project / "block").touch()
        else:
            assert action == "run"
            subprocess.run(invocation, capture_output=True, timeout=30, check=False)
if recovery_dir is not None:
    if not resume:
        assert session_id is not None
        session_file.write_text(session_id)
    if prompt == "fixture-worker-crash":
        Path("crash-note.txt").write_text("Written before worker exit.\n")
        print("fixture worker terminated after writing crash-note.txt", file=sys.stderr)
        sys.exit(7)
    if prompt.startswith("gate-A:") or prompt == "fixture-interrupted-resume":
        parent = os.getppid()
        (recovery_dir / f"ready-{parent}").touch()
        deadline = time.monotonic() + 20
        while not (recovery_dir / "release").exists() and time.monotonic() < deadline:
            if os.getppid() != parent:
                # Make the abrupt-runner fixture self-cleaning without host privileges.
                (recovery_dir / f"stopped-{parent}").touch()
                sys.exit(1)
            time.sleep(0.02)
assert os.environ["DRY_WORKER_DEPTH"] == "1"
if expected_profile := os.environ.get("FIXTURE_EXPECT_NATIVE_PROFILE"):
    assert os.environ["CLAUDE_CONFIG_DIR"] == expected_profile
if termination := os.environ.get("FIXTURE_SIGKILL_OUTPUT"):
    print("fixture stderr", file=sys.stderr, flush=True)
    if termination == "truncated":
        print('{"type":"result","result":"片段', end="", flush=True)
    elif termination == "complete":
        print(
            json.dumps(
                {
                    "type": "result",
                    "subtype": "error_during_execution",
                    "session_id": "e231118b-c849-483f-a935-d1bd612b5333",
                    "result": "部分回答\n",
                    "errors": ["fixture native failure"],
                },
                ensure_ascii=False,
            ),
            flush=True,
        )
    os.kill(os.getpid(), signal.SIGKILL)
session_id = os.environ.get("FIXTURE_RESULT_SESSION", session_id)
if native_result := os.environ.get("FIXTURE_NATIVE_RESULT"):
    print(
        json.dumps(
            {
                "type": "result",
                "subtype": "error_during_execution",
                "session_id": session_id,
                **json.loads(native_result),
            }
        )
    )
    sys.exit(1)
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
            "structured_output": json.loads(os.environ["FIXTURE_CANDIDATE"])
            if "FIXTURE_CANDIDATE" in os.environ
            else {"answer": response, "artifacts": []},
            "usage": {"input_tokens": 11, "output_tokens": 22},
        },
        ensure_ascii=False,
    )
)
