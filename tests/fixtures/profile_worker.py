"""Fake native harness for profile, login, defaults, and session tests."""

import json
import os
import sys
import time
from pathlib import Path
from uuid import uuid4

backend = sys.argv[1]
args = sys.argv[2:]
home = Path(os.environ["FIXTURE_ACCOUNT_HOME"])
profile = home / ".drydock-agents" / backend
assert Path(os.environ["HOME"]) == (profile if backend == "agy" else home)
if backend == "claude":
    assert (
        os.environ["CLAUDE_CONFIG_DIR"]
        == os.environ["CLAUDE_SECURESTORAGE_CONFIG_DIR"]
        == str(profile)
    )
if backend == "codex":
    assert os.environ["CODEX_HOME"] == str(profile)
for key in (
    "ANTHROPIC_API_KEY",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "CODEX_SQLITE_HOME",
    "CODEX_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "AGY_ADC_AUTH",
):
    assert key not in os.environ
assert os.environ["HTTPS_PROXY"] == "http://proxy.invalid"
auth = profile / "fixture-auth"
if (
    args
    == {"claude": ["auth", "login"], "codex": ["login"], "agy": ["acp", "--login"]}[
        backend
    ]
):
    assert all(os.isatty(n) for n in (0, 1, 2)) and Path.cwd() == profile
    with open(os.environ["FIXTURE_TRACE"], "a") as trace:
        trace.write(backend + " interactive-login " + " ".join(args) + "\n")
    if os.getenv("FIXTURE_LOGIN_FAIL") == backend:
        raise SystemExit(1)
    auth.touch()
    raise SystemExit(0)
assert os.getsid(0) == os.getpid() and not any(os.isatty(n) for n in (0, 1, 2))
try:
    terminal = os.open("/dev/tty", os.O_RDONLY)
except OSError:
    pass
else:
    os.close(terminal)
    raise AssertionError("child has a controlling terminal")

if args == ["--version"]:
    print(
        os.environ.get("FIXTURE_AGY_VERSION", "1.5.28") if backend == "agy" else "1.2.3"
    )
    raise SystemExit(0)
with open(os.environ["FIXTURE_TRACE"], "a") as trace:
    trace.write(backend + " " + args[0] + "\n")
if (
    args
    == {
        "claude": ["auth", "status"],
        "codex": ["login", "status"],
        "agy": ["login", "--status"],
    }[backend]
):
    print("Signed in as private@example.org")
    unclear = os.getenv("FIXTURE_STATUS_UNCLEAR") == backend
    raise SystemExit(2 if unclear else 0 if auth.exists() else 1)
expired = bool(os.getenv("FIXTURE_EXPIRED"))
needs_login = (
    backend in os.getenv("FIXTURE_SETUP_NEEDED", "").split(",") and not auth.exists()
)
if args[:2] == ["mcp", "list"]:
    print("[]")
    raise SystemExit(0)
if args[:2] == ["-p", "/permissions"]:
    if expired or needs_login:
        print(json.dumps({"status": "ERROR", "error": "Authentication required"}))
        raise SystemExit(1)
    print(
        json.dumps(
            {
                "status": "SUCCESS",
                "command": {
                    "name": "permissions",
                    "data": {
                        "permissions": [
                            {"scope": "global", "deny": ["command(deny-fixture)"]}
                        ],
                    },
                },
            }
        )
    )
    raise SystemExit(0)
if expired:
    print(
        {
            "claude": "Login expired · Please run /login",
            "codex": "unexpected status 401 Unauthorized: Missing bearer or basic authentication in header",
            "agy": "Error: authentication required. Run 'agy' to log in, then retry.",
        }[backend],
        file=sys.stderr,
    )
    raise SystemExit(1)
if backend == "claude" and os.getenv("FIXTURE_PLAIN_401"):
    print("Failed to authenticate. API Error: 401 Error response", file=sys.stderr)
    raise SystemExit(1)

saved = Path("native-fixture-session.json")
resume = any(x in args for x in ("--resume", "resume", "--conversation"))
if resume:
    session, original = json.loads(saved.read_text())
    assert session in args
else:
    session = str(uuid4())
if backend == "agy":
    print(json.dumps({"event": "init", "conversation_id": session}), flush=True)
    encoded = sys.stdin.readline()
    if not encoded:
        raise SystemExit(1)
    prompt = json.loads(json.loads(encoded)["message"]["content"])["task"]
    rules = json.loads(Path(args[args.index("--settings") + 1]).read_text())
    assert "command(deny-fixture)" in rules["permissions"]["deny"]
else:
    prompt = json.load(sys.stdin)["task"]
if not resume:
    original = prompt
    saved.write_text(json.dumps([session, prompt]))
if os.getenv("FIXTURE_RECORD_ARGV"):
    Path("worker-argv.json").write_text(json.dumps(args))
if os.getenv("FIXTURE_RECORD_ENV"):
    Path("worker-env.json").write_text(
        json.dumps({"DRY_WORKER_WEB": os.environ.get("DRY_WORKER_WEB")})
    )
if prompt == "hold defaults" and (gate := os.environ.get("FIXTURE_DEFAULTS_GATE")):
    gate = Path(gate)
    (gate / "ready").touch()
    deadline = time.monotonic() + 10
    while not (gate / "release").exists():
        assert time.monotonic() < deadline
        time.sleep(0.02)
if barrier := os.environ.get("FIXTURE_PROFILE_BARRIER"):
    barrier = Path(barrier)
    (barrier / str(os.getpid())).touch()
    deadline = time.monotonic() + 5
    while len(list(barrier.iterdir())) < 2:
        assert time.monotonic() < deadline, "worker did not overlap its peer"
        time.sleep(0.02)
if gate := os.environ.get("FIXTURE_PROGRESS_GATE"):
    gate = Path(gate)
    (gate / f"{backend}.ready").touch()
    deadline = time.monotonic() + 30
    while not (gate / f"{backend}.release").exists():
        assert time.monotonic() < deadline
        time.sleep(0.02)
options = profile / "fixture-defaults.json"
defaults = (
    json.loads(options.read_text())
    if options.exists()
    else {"model": f"{backend}-default", "effort": "medium"}
)
model = next(
    (value.split("=", 1)[1] for value in args if value.startswith("--model=")), None
)
if "--model" in args:
    model = args[args.index("--model") + 1]
effort = next(
    (value.split("=", 1)[1] for value in args if value.startswith("--effort=")), None
)
if "--effort" in args:
    effort = args[args.index("--effort") + 1]
if backend == "codex":
    effort = next(
        (
            json.loads(value.split("=", 1)[1])
            for value in args
            if value.startswith("model_reasoning_effort=")
        ),
        None,
    )
answer = (
    f"{original}|{prompt}|{model or defaults['model']}|{effort or defaults['effort']}"
)
if backend == "claude":
    print(
        json.dumps(
            {
                "type": "result",
                "subtype": "success",
                "session_id": session,
                "result": answer,
                "structured_output": {"answer": answer, "artifacts": []},
            }
        )
    )
elif backend == "codex":
    print(json.dumps({"type": "thread.started", "thread_id": session}))
    print(
        json.dumps(
            {
                "type": "item.completed",
                "item": {
                    "type": "agent_message",
                    "text": json.dumps({"answer": answer, "artifacts": []}),
                },
            }
        )
    )
    print(json.dumps({"type": "turn.completed"}))
else:
    print(
        json.dumps(
            {
                "event": "result",
                "result": {
                    "status": "SUCCESS",
                    "conversation_id": session,
                    "response": {"answer": answer, "artifacts": []},
                },
            }
        )
    )
