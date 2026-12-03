import asyncio
import errno
import json
import os
import pty
import re
import select
import shlex
import subprocess
import sys
import termios
import threading
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from contextlib import AsyncExitStack
from importlib.resources import files
from pathlib import Path

import pytest
from tasks_stdio import mcp_stdio

from drydock_agents.adapters import BACKENDS
from drydock_agents.core.runner import Runner
from drydock_agents.core.schemas import StartRequest, Status
from drydock_agents.core.settings import DefaultEdits, Settings, update_enabled_backends

PROBE = r"""
import json, os, sys, time
from pathlib import Path
from uuid import uuid4

backend = sys.argv[1]
args = sys.argv[2:]
home = Path(os.environ["FIXTURE_ACCOUNT_HOME"])
profile = home / ".drydock-agents" / backend
assert Path(os.environ["HOME"]) == (profile if backend == "agy" else home)
if backend == "claude":
    assert os.environ["CLAUDE_CONFIG_DIR"] == os.environ["CLAUDE_SECURESTORAGE_CONFIG_DIR"] == str(profile)
if backend == "codex":
    assert os.environ["CODEX_HOME"] == str(profile)
for key in ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "CODEX_SQLITE_HOME",
            "CODEX_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "AGY_ADC_AUTH"):
    assert key not in os.environ
assert os.environ["HTTPS_PROXY"] == "http://proxy.invalid"
auth = profile / "fixture-auth"
if args == {"claude": ["auth", "login"], "codex": ["login"], "agy": ["acp", "--login"]}[backend]:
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
    print("1.2.3")
    raise SystemExit(0)
with open(os.environ["FIXTURE_TRACE"], "a") as trace:
    trace.write(backend + " " + args[0] + "\n")
expired = bool(os.getenv("FIXTURE_EXPIRED"))
needs_login = backend in os.getenv("FIXTURE_SETUP_NEEDED", "").split(",") and not auth.exists()
if args[:2] == ["auth", "status"]:
    print(json.dumps({"loggedIn": not (expired or needs_login)}))
    raise SystemExit(int(expired or needs_login))
if args == ["login", "status"]:
    print("Not logged in" if needs_login else "Logged in", file=sys.stderr)
    raise SystemExit(int(needs_login))
if args[:2] == ["mcp", "list"]:
    print("[]")
    raise SystemExit(0)
if args[:2] == ["-p", "/permissions"]:
    if expired or needs_login:
        print(json.dumps({"status": "ERROR", "error": "Authentication required"}))
        raise SystemExit(1)
    print(json.dumps({"status": "SUCCESS", "command": {"name": "permissions", "data": {
        "permissions":[{"scope": "global", "deny": ["command(deny-fixture)"]}],
    }}}))
    raise SystemExit(0)
if expired:
    print("HTTP 401 unauthorized", file=sys.stderr)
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
    rules = json.loads(Path(args[args.index("--settings")+1]).read_text())
    assert "command(deny-fixture)" in rules["permissions"]["deny"]
else:
    prompt = json.load(sys.stdin)["task"]
if not resume:
    original = prompt
    saved.write_text(json.dumps([session, prompt]))
if os.getenv("FIXTURE_RECORD_ARGV"):
    Path("worker-argv.json").write_text(json.dumps(args))
if prompt == "hold defaults" and (gate := os.environ.get("FIXTURE_DEFAULTS_GATE")):
    gate = Path(gate)
    (gate / "ready").touch()
    deadline = time.monotonic() + 10
    while not (gate / "release").exists():
        assert time.monotonic() < deadline
        time.sleep(0.02)
if barrier := os.environ.get("FIXTURE_PROFILE_BARRIER"):
    barrier = Path(barrier)
    (barrier / backend).touch()
    deadline = time.monotonic() + 5
    while len(list(barrier.iterdir())) < 2:
        assert time.monotonic() < deadline, "worker did not overlap the other backend"
        time.sleep(0.02)
if gate := os.environ.get("FIXTURE_PROGRESS_GATE"):
    gate = Path(gate)
    (gate / f"{backend}.ready").touch()
    deadline = time.monotonic() + 30
    while not (gate / f"{backend}.release").exists():
        assert time.monotonic() < deadline
        time.sleep(0.02)
options = profile / "fixture-defaults.json"
defaults = json.loads(options.read_text()) if options.exists() else {"model": f"{backend}-default", "effort": "medium"}
model = next((value.split("=", 1)[1] for value in args if value.startswith("--model=")), None)
if "--model" in args:
    model = args[args.index("--model") + 1]
effort = next((value.split("=", 1)[1] for value in args if value.startswith("--effort=")), None)
if "--effort" in args:
    effort = args[args.index("--effort") + 1]
if backend == "codex":
    effort = next((json.loads(value.split("=", 1)[1]) for value in args
                   if value.startswith("model_reasoning_effort=")), None)
answer = f"{original}|{prompt}|{model or defaults['model']}|{effort or defaults['effort']}"
if backend == "claude":
    print(json.dumps({"type": "result", "subtype": "success", "session_id": session, "result": answer, "structured_output": {"answer": answer, "artifacts": []}}))
elif backend == "codex":
    print(json.dumps({"type":"thread.started","thread_id":session}))
    print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":json.dumps({"answer": answer, "artifacts": []})}}))
    print(json.dumps({"type":"turn.completed"}))
else:
    print(json.dumps({"event":"result","result":{"status":"SUCCESS","conversation_id":session,"response": {"answer": answer, "artifacts": []}}}))
"""


@pytest.fixture
def profile_workers(fixture_env, account_profiles, monkeypatch):
    trace = fixture_env / "trace"
    script = fixture_env / "native_fixture.py"
    script.write_text(PROBE)
    for backend in ("claude", "codex", "agy"):
        path = fixture_env / "bin" / backend
        path.write_text(
            "#!/bin/sh\nexec "
            + shlex.join((sys.executable, str(script), backend))
            + ' "$@"\n'
        )
        path.chmod(0o700)
        (account_profiles / backend / "fixture-defaults.json").write_text(
            json.dumps({"model": f"{backend}-default", "effort": "medium"})
        )
    override = fixture_env / "daily"
    override.mkdir()
    for key in (
        "HOME",
        "CODEX_HOME",
        "CODEX_SQLITE_HOME",
        "CLAUDE_CONFIG_DIR",
        "CLAUDE_SECURESTORAGE_CONFIG_DIR",
    ):
        monkeypatch.setenv(key, str(override))
    for key in (
        "ANTHROPIC_API_KEY",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "CODEX_API_KEY",
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "AGY_ADC_AUTH",
    ):
        monkeypatch.setenv(key, "synthetic-ambient")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid")
    monkeypatch.setenv("FIXTURE_TRACE", str(trace))
    return account_profiles


def run_cli(fixture_entry, cwd, operation, **request):
    prompt = request.pop("task")
    args = (
        item
        for key, value in request.items()
        for item in ("--" + key.replace("_", "-"), value)
    )
    output = subprocess.run(
        [*fixture_entry, operation, "--json", *args],
        cwd=cwd,
        input=prompt,
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )
    return output.returncode, json.loads(output.stdout)


def binding(result):
    return {key: result[key] for key in ("backend", "session_id", "workspace")}


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["claude", "codex", "agy"])
async def test_profiles_cross_entry_from_different_host_cwds(
    fixture_env,
    profile_workers,
    fixture_entry,
    backend,
):
    first_cwd, second_cwd = fixture_env / "cli-cwd", fixture_env / "mcp-cwd"
    first_cwd.mkdir()
    second_cwd.mkdir()
    code, first = run_cli(
        fixture_entry, first_cwd, "start", backend=backend, task="first"
    )
    assert code == 0
    assert first["config_dir"] == str(profile_workers / backend)
    assert first["response"] == f"first|first|{backend}-default|medium"
    async with mcp_stdio(fixture_entry, second_cwd) as mcp:

        async def run_mcp(operation, **request):
            handle = await mcp.call_task(operation, **request)
            return (await mcp.terminal(handle))["result"]["structuredContent"]

        second = await run_mcp(
            "resume",
            **binding(first),
            task="follow-up",
            model="override",
            effort="high",
        )
        assert binding(second) == binding(first)
        assert second["response"] == "first|follow-up|override|high"
        restored = await run_mcp("resume", **binding(first), task="restore default")
        assert restored["response"] == f"first|restore default|{backend}-default|medium"
        third = await run_mcp("start", backend=backend, task="independent")
    assert third["workspace"] != first["workspace"]
    assert third["session_id"] != first["session_id"]
    code, fourth = run_cli(
        fixture_entry, first_cwd, "resume", **binding(third), task="follow-up"
    )
    assert code == 0 and binding(fourth) == binding(third)
    assert fourth["config_dir"] == first["config_dir"]
    assert fourth["response"] == f"independent|follow-up|{backend}-default|medium"
    for result in (first, second, restored, third, fourth):
        assert result["structured_response"] == {
            "answer": result["response"],
            "artifacts": [],
        }
    assert not list((fixture_env / "daily").iterdir())


@pytest.mark.asyncio
async def test_parallel_backends_keep_separate_child_profiles(
    fixture_env, profile_workers, monkeypatch
):
    barrier = fixture_env / "barrier"
    barrier.mkdir()
    monkeypatch.setenv("FIXTURE_PROFILE_BARRIER", str(barrier))
    runner = Runner(Settings.load(), BACKENDS, "test")
    first, second = await asyncio.gather(
        runner.run(StartRequest(backend="claude", task="first")),
        runner.run(StartRequest(backend="agy", task="second")),
    )
    assert first.status == second.status == Status.COMPLETED
    assert first.config_dir == str(profile_workers / "claude")
    assert second.config_dir == str(profile_workers / "agy")
    assert first.workspace != second.workspace


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("backend", "condition", "expected"),
    [
        ("agy", "missing", "worker_profile_missing"),
        ("agy", "inaccessible", "worker_profile_unavailable"),
        ("agy", "expired", "authentication_failed"),
        ("claude", "expired", "authentication_failed"),
        ("claude", "plain_401", "authentication_failed"),
        ("codex", "expired", "authentication_failed"),
    ],
)
async def test_profile_failure_agrees_across_cli_and_mcp(
    fixture_env,
    profile_workers,
    fixture_entry,
    monkeypatch,
    backend,
    condition,
    expected,
):
    profile = profile_workers / backend
    if condition == "missing":
        (profile / "fixture-defaults.json").unlink()
        profile.rmdir()
    if condition == "inaccessible":
        profile.chmod(0o600)
    if condition == "expired":
        monkeypatch.setenv("FIXTURE_EXPIRED", "1")
    if condition == "plain_401":
        monkeypatch.setenv("FIXTURE_PLAIN_401", "1")
    code, failed = run_cli(
        fixture_entry, fixture_env, "start", backend=backend, task="never dispatch"
    )
    assert code == 1 and failed["error"]["code"] == expected
    assert failed["session_id"] is None and failed["response"] is None
    section = {"claude": "claude-code", "codex": "codex", "agy": "antigravity-cli"}[
        backend
    ]
    assert f"docs/Worker-Profiles.md#{section}" in failed["error"]["remedy"]
    assert failed["error"]["value"] == str(profile)
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        handle = await mcp.start(backend=backend, task="never dispatch")
        other = (await mcp.terminal(handle))["result"]["structuredContent"]
    assert {k: v for k, v in failed["error"].items() if k != "host"} == {
        k: v for k, v in other["error"].items() if k != "host"
    }
    if condition in ("missing", "inaccessible"):
        assert not (fixture_env / "trace").exists()
        assert not (fixture_env / "workspaces").exists()
    if backend == "agy" and condition == "expired":
        assert (fixture_env / "trace").read_text().splitlines() == ["agy -p", "agy -p"]


UP = b"\x1b[A"
DOWN = b"\x1b[B"
ENTER = b"\r"
SETUP = ("Worker setup", DOWN + ENTER)
DISABLE = ("Worker setup", DOWN * 2 + ENTER)
EDIT_DEFAULTS = "Edit model and effort preferences"


def run_init(fixture_entry, cwd, *steps, before_selection=None, before_response=None):
    master, terminal = pty.openpty()
    try:
        termios.tcsetwinsize(terminal, (24, 100))
        with subprocess.Popen(
            [*fixture_entry, "init"],
            cwd=cwd,
            env=os.environ | {"TERM": "xterm-256color"},
            stdin=terminal,
            stdout=terminal,
            stderr=terminal,
        ) as process:
            os.close(terminal)
            terminal = None
            output = bytearray()
            search_from = 0
            sent = 0
            defaults_answered = False
            deadline = time.monotonic() + 15
            try:
                while True:
                    ready, _, _ = select.select(
                        [master], [], [], max(0, deadline - time.monotonic())
                    )
                    assert ready, output.decode(errors="replace")
                    try:
                        chunk = os.read(master, 4096)
                    except OSError as exc:
                        if exc.errno != errno.EIO:
                            raise
                        break
                    if not chunk:
                        break
                    output.extend(chunk)
                    next_prompt = steps[sent][0] if sent < len(steps) else None
                    if (
                        not defaults_answered
                        and next_prompt != EDIT_DEFAULTS
                        and EDIT_DEFAULTS.encode() in output[search_from:]
                    ):
                        os.write(master, ENTER)
                        defaults_answered = True
                        search_from = len(output)
                    if sent < len(steps):
                        prompt, keys = steps[sent]
                        recent = output[search_from:].decode(errors="replace")
                        if prompt in recent or prompt in without_sgr(recent):
                            if before_selection and prompt.startswith("Select workers"):
                                before_selection()
                            if before_response:
                                before_response(prompt)
                            os.write(master, keys)
                            if prompt == EDIT_DEFAULTS:
                                defaults_answered = True
                            sent += 1
                            search_from = len(output)
                assert sent == len(steps), output.decode(errors="replace")
                return process.wait(timeout=2), output.decode(errors="replace")
            finally:
                if process.poll() is None:
                    process.kill()
    finally:
        os.close(master)
        if terminal is not None:
            os.close(terminal)


def without_sgr(output: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", output)


async def mcp_round(mcp, operation, **request):
    handle = await mcp.call_task(operation, **request)
    return (await mcp.terminal(handle))["result"]["structuredContent"]


async def mcp_backends(mcp):
    reply = await mcp.request("tools/call", {"name": "list_backends", "arguments": {}})
    return {
        info["backend"]: info for info in reply["result"]["structuredContent"]["result"]
    }


def test_init_pty_markers_and_worker_colors(
    fixture_entry, fixture_env, profile_workers, monkeypatch
):
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("PROMPT_TOOLKIT_COLOR_DEPTH", "DEPTH_4_BIT")
    codex = fixture_env / "bin/codex"
    codex.write_text(
        '#!/bin/sh\n[ "$1" = --version ] || exit 1\n'
        "printf 'codex version\\n' >> \"$FIXTURE_TRACE\"\nprintf '1.2.3\\n'\n"
    )
    code, output = run_init(
        fixture_entry,
        fixture_env,
        ("Select workers to enable", DOWN + b" "),
        ("\x1b[0;35;4mClaude Code", b"\x03"),
    )
    assert code == 1, output
    assert "\x1b[0;36;4mCodex" in output
    assert "\x1b[0;35mClaude Code" in output
    assert "\x1b[0;32mAgy" in output
    assert "\x1b[0;33;4m(1.2.3)" in output
    assert "\x1b[0;33m(version unknown)" in output
    assert "\x1b[0;4m[x]" in output
    config = profile_workers / "config.toml"
    assert not config.exists()
    config.write_text('enabled_backends = ["codex", "claude", "agy"]\n')
    trace = fixture_env / "trace"
    for action, title in (
        (SETUP, "Select workers to set up"),
        (DISABLE, "Select workers to disable"),
    ):
        before = trace.read_bytes()
        code, output = run_init(fixture_entry, fixture_env, action, (title, ENTER))
        assert code == 0, output
        assert "[x] Done" in output
        assert "[ ] Set up workers" in output
        assert "[ ] Disable workers" in output
        assert "\x1b[0;36;4mCodex" in output
        assert "\x1b[0;35mClaude Code" in output
        assert "\x1b[0;32mAgy" in output
        assert "\x1b[36mcodex\x1b[0m, \x1b[35mclaude\x1b[0m, \x1b[32magy" in output
        if action == DISABLE:
            assert trace.read_bytes() == before
            assert "(1.2.3)" not in output and "(version unknown)" not in output
        else:
            assert "\x1b[0;33;4m(1.2.3)" in output
            assert "\x1b[0;33m(version unknown)" in output

    monkeypatch.setenv("NO_COLOR", "1")
    code, output = run_init(
        fixture_entry, fixture_env, SETUP, ("Select workers to set up", ENTER)
    )
    assert code == 0, output
    assert not re.search(r"\x1b\[(?:0;)?(?:32|33|35|36)[;m]", output)
    plain = without_sgr(output)
    assert "[x] Done" in plain and "[ ] Set up workers" in plain
    assert "[ ] Codex (1.2.3)" in plain
    assert "[ ] Claude Code (version unknown)" in plain
    assert "[ ] Agy (version unknown)" in plain

    monkeypatch.delenv("NO_COLOR")
    (fixture_env / "bin/claude").unlink()
    code, output = run_init(
        fixture_entry,
        fixture_env,
        SETUP,
        ("Select workers to set up", DOWN + b" " + ENTER),
    )
    assert code == 0, output
    assert "Enabled on disk but missing from PATH: \x1b[35mclaude" in output
    assert "Processed workers: \x1b[32magy" in output


def test_init_checkbox_adds_and_disables_without_using_env_for_disk_selection(
    fixture_entry, fixture_env, profile_workers, monkeypatch
):
    path = profile_workers / "config.toml"
    monkeypatch.setenv("DRY_WORKER_BACKENDS", "agy")
    code, output = run_init(
        fixture_entry, fixture_env, ("Select workers to enable", ENTER)
    )
    assert code == 0 and not path.exists(), output
    assert "[ ]" in output

    code, output = run_init(
        fixture_entry,
        fixture_env,
        ("Select workers to enable", b" " + DOWN * 2 + UP + b" " + ENTER),
    )
    assert code == 0, output
    assert "DRY_WORKER_BACKENDS override for this process: agy" in output
    assert tomllib.loads(path.read_text()) == {"enabled_backends": ["codex", "claude"]}
    assert path.stat().st_mode & 0o777 == 0o600
    before = path.stat().st_ino
    monkeypatch.delenv("DRY_WORKER_BACKENDS")
    code, output = run_init(fixture_entry, fixture_env, ("Worker setup", ENTER))
    assert code == 0 and path.stat().st_ino == before, output
    assert "Enabled on disk: codex, claude" in without_sgr(output)
    assert "DRY_WORKER_BACKENDS" not in output
    code, output = run_init(
        fixture_entry, fixture_env, SETUP, ("Select workers to set up", ENTER)
    )
    assert code == 0 and path.stat().st_ino == before, output

    (fixture_env / "bin/claude").unlink()
    code, output = run_init(
        fixture_entry,
        fixture_env,
        SETUP,
        ("Select workers to set up", DOWN + b" " + ENTER),
    )
    assert code == 0, output
    assert tomllib.loads(path.read_text()) == {
        "enabled_backends": ["codex", "claude", "agy"]
    }
    assert "Enabled on disk but missing from PATH: claude" in without_sgr(output)
    before = path.stat()
    contents = path.read_bytes()
    with monkeypatch.context() as context:
        context.setenv("DRY_WORKER_BACKENDS", "codex")
        code, output = run_init(
            fixture_entry,
            fixture_env,
            SETUP,
            ("Select workers to set up", DOWN + b" " + ENTER),
        )
    assert code == 0 and "Processed workers: agy" in without_sgr(output), output
    assert "Enabled on disk: codex, claude, agy" in without_sgr(output)
    after = path.stat()
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)
    assert path.read_bytes() == contents
    trace = (fixture_env / "trace").read_bytes()
    code, output = run_init(
        fixture_entry,
        fixture_env,
        DISABLE,
        ("Select workers to disable", b" " + DOWN + b" " + ENTER),
    )
    assert code == 0, output
    assert tomllib.loads(path.read_text()) == {"enabled_backends": ["agy"]}
    assert (fixture_env / "trace").read_bytes() == trace
    assert (profile_workers / "claude" / "fixture-defaults.json").exists()
    code, output = run_init(
        fixture_entry, fixture_env, DISABLE, ("Select workers to disable", b" " + ENTER)
    )
    assert code == 0, output
    assert tomllib.loads(path.read_text()) == {"enabled_backends": []}


def test_init_cancel_and_later_login_failure_keep_previous_file(
    fixture_entry, fixture_env, profile_workers, monkeypatch
):
    path = profile_workers / "config.toml"
    initial = b'enabled_backends = ["codex"]\n'
    path.write_bytes(initial)
    monkeypatch.setenv("FIXTURE_SETUP_NEEDED", "claude,agy")
    code, output = run_init(
        fixture_entry, fixture_env, SETUP, ("Select workers to set up", b" \x03")
    )
    assert code == 1 and path.read_bytes() == initial, output
    assert not (fixture_env / "trace").exists()
    code, output = run_init(
        fixture_entry,
        fixture_env,
        SETUP,
        ("Select workers to set up", DOWN * 2 + b" " + ENTER),
        ("Native sign-in for agy", b"cancel\n"),
    )
    assert code == 1 and path.read_bytes() == initial, output
    assert "interactive-login" not in (fixture_env / "trace").read_text()

    monkeypatch.setenv("FIXTURE_LOGIN_FAIL", "agy")
    code, output = run_init(
        fixture_entry,
        fixture_env,
        SETUP,
        ("Select workers to set up", DOWN + b" " + DOWN + b" " + ENTER),
        ("Native sign-in for claude", b"login\n"),
        ("Native sign-in for agy", b"login\n"),
    )
    assert code == 2 and "[init_login_failed]" in output, output
    assert path.read_bytes() == initial
    assert (profile_workers / "claude" / "fixture-auth").exists()


def test_concurrent_init_setup_and_disable_merge_latest_selection(
    fixture_entry, fixture_env, profile_workers
):
    path = profile_workers / "config.toml"
    path.write_text('enabled_backends = ["codex", "claude"]\n')
    both_open = threading.Barrier(2, timeout=10)
    with ThreadPoolExecutor(max_workers=2) as pool:
        added = pool.submit(
            run_init,
            fixture_entry,
            fixture_env,
            SETUP,
            ("Select workers to set up", DOWN * 2 + b" " + ENTER),
            before_selection=both_open.wait,
        )
        removed = pool.submit(
            run_init,
            fixture_entry,
            fixture_env,
            DISABLE,
            ("Select workers to disable", DOWN + b" " + ENTER),
            before_selection=both_open.wait,
        )
        for future in (added, removed):
            code, output = future.result()
            assert code == 0, output
    assert tomllib.loads(path.read_text()) == {"enabled_backends": ["codex", "agy"]}


def test_init_agy_login_exits_and_rechecks_before_saving(
    fixture_entry, fixture_env, profile_workers, monkeypatch
):
    monkeypatch.setenv("FIXTURE_SETUP_NEEDED", "agy")
    code, output = run_init(
        fixture_entry,
        fixture_env,
        ("Select workers to enable", DOWN * 2 + b" " + ENTER),
        ("Native sign-in for agy", b"login\n"),
    )
    assert code == 0 and "Saved enabled backends" in output, output
    assert tomllib.loads((profile_workers / "config.toml").read_text()) == {
        "enabled_backends": ["agy"]
    }
    assert (fixture_env / "trace").read_text().splitlines() == [
        "agy -p",
        "agy interactive-login acp --login",
        "agy -p",
    ]


def test_init_can_skip_login_for_callable_offline_codex(
    fixture_entry, fixture_env, profile_workers, monkeypatch
):
    monkeypatch.setenv("FIXTURE_SETUP_NEEDED", "codex")
    code, output = run_init(
        fixture_entry,
        fixture_env,
        ("Select workers to enable", b" " + ENTER),
        ("Native sign-in for codex", b"skip\n"),
    )
    assert code == 0 and "Skipped native sign-in for codex" in output, output
    assert "Processed workers: codex" in without_sgr(output)
    assert tomllib.loads((profile_workers / "config.toml").read_text()) == {
        "enabled_backends": ["codex"]
    }
    code, result = run_cli(
        fixture_entry, fixture_env, "start", backend="codex", task="offline"
    )
    assert code == 0 and result["response"] == "offline|offline|codex-default|medium"
    trace = (fixture_env / "trace").read_text()
    assert "codex login\n" in trace and "interactive-login" not in trace


@pytest.mark.asyncio
async def test_live_mcp_file_selection_refresh_and_server_override(
    fixture_entry, fixture_env, profile_workers
):
    code, output = run_init(
        fixture_entry,
        fixture_env,
        ("Select workers to enable", b" " + DOWN + b" " + ENTER),
    )
    assert code == 0, output
    path = profile_workers / "config.toml"
    async with (
        mcp_stdio(fixture_entry, fixture_env) as shared,
        mcp_stdio(
            fixture_entry,
            fixture_env,
            env=os.environ | {"DRY_WORKER_BACKENDS": "codex"},
        ) as codex,
        mcp_stdio(
            fixture_entry,
            fixture_env,
            env=os.environ | {"DRY_WORKER_BACKENDS": "claude"},
        ) as claude,
    ):
        before = await mcp_backends(shared)
        assert before["claude"]["enabled"] and before["claude"]["available"]
        assert before["agy"]["installed"] and not before["agy"]["enabled"]
        first = await mcp_round(shared, "start", backend="claude", task="first")
        assert first["status"] == "completed", first
        previous_file = path.read_bytes()
        trace_path = fixture_env / "trace"
        previous_trace = trace_path.read_text()
        for operation, options in (
            ("start", {"backend": "claude"}),
            ("resume", binding(first)),
        ):
            result = await mcp_round(codex, operation, task="refused", **options)
            assert result["error"]["code"] == "backend_disabled", result
        assert trace_path.read_text() == previous_trace
        assert path.read_bytes() == previous_file
        second = await mcp_round(codex, "start", backend="codex", task="other")
        assert second["status"] == "completed", second
        code, resumed = run_cli(
            fixture_entry, fixture_env, "resume", **binding(second), task="round two"
        )
        assert code == 0 and binding(resumed) == binding(second)
        code, output = run_init(
            fixture_entry,
            fixture_env,
            DISABLE,
            ("Select workers to disable", DOWN + b" " + ENTER),
        )
        assert code == 0, output
        assert tomllib.loads(path.read_text()) == {"enabled_backends": ["codex"]}
        listing = await mcp_backends(shared)
        assert listing["claude"]["installed"] and not listing["claude"]["enabled"]
        assert listing["claude"]["reason"] == "backend_disabled"
        assert (await mcp_backends(claude))["claude"]["available"]
        previous_trace = trace_path.read_text()
        for operation, options in (
            ("start", {"backend": "claude"}),
            ("resume", binding(first)),
        ):
            result = await mcp_round(shared, operation, task="refused", **options)
            assert result["error"]["code"] == "backend_disabled", result
        code, refused = run_cli(
            fixture_entry, fixture_env, "resume", **binding(first), task="refused"
        )
        assert code == 2 and refused["error"]["code"] == "backend_disabled"
        assert trace_path.read_text() == previous_trace
        overridden = await mcp_round(
            claude, "resume", **binding(first), task="still enabled"
        )
        assert binding(overridden) == binding(first)
        code, output = run_init(
            fixture_entry,
            fixture_env,
            SETUP,
            ("Select workers to set up", DOWN + b" " + ENTER),
        )
        assert code == 0, output
        continued = await mcp_round(
            shared, "resume", **binding(first), task="back again"
        )
        assert binding(continued) == binding(first)
        assert continued["response"] == "first|back again|claude-default|medium"


@pytest.mark.asyncio
async def test_mcp_env_only_prepares_profile_without_interaction_or_writeback(
    fixture_entry, fixture_env, profile_workers, monkeypatch
):
    profile = profile_workers / "agy"
    (profile / "fixture-defaults.json").unlink()
    profile.rmdir()
    path = profile_workers / "config.toml"
    monkeypatch.setenv("FIXTURE_SETUP_NEEDED", "agy")
    async with mcp_stdio(
        fixture_entry, fixture_env, env=os.environ | {"DRY_WORKER_BACKENDS": "agy"}
    ) as mcp:
        listing = await mcp_backends(mcp)
        assert listing["agy"]["available"] and not listing["claude"]["enabled"]
        assert not profile.exists() and not path.exists()
        failure = await mcp_round(mcp, "start", backend="agy", task="await setup")
        assert failure["error"]["code"] == "authentication_failed", failure
        assert "dry-worker init" in failure["error"]["remedy"]
        assert profile.stat().st_mode & 0o777 == 0o700
        assert not path.exists()
        (profile / "fixture-auth").touch()
        result = await mcp_round(mcp, "start", backend="agy", task="authorized fixture")
        assert result["status"] == "completed", result
    code, resumed = run_cli(
        fixture_entry, fixture_env, "resume", **binding(result), task="legacy CLI"
    )
    assert code == 0 and binding(resumed) == binding(result)
    assert not path.exists()
    assert "interactive-login" not in (fixture_env / "trace").read_text()


@pytest.mark.asyncio
async def test_invalid_selection_fails_closed_and_env_takes_precedence(
    fixture_entry, fixture_env, profile_workers, monkeypatch
):
    path = profile_workers / "config.toml"
    path.write_text('enabled_backends = ["claude", "typo"]\n')
    code, error = run_cli(
        fixture_entry, fixture_env, "start", backend="claude", task="blocked"
    )
    assert code == 2 and error["error"]["code"] == "backend_selection_invalid"
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        error = await mcp.request(
            "tools/call", {"name": "list_backends", "arguments": {}}
        )
        assert error["result"]["isError"]
        detail = error["result"]["content"][0]["text"]
        assert (
            "[backend_selection_invalid]" in detail and "DRY_WORKER_BACKENDS" in detail
        )
        refused = await mcp_round(mcp, "start", backend="claude", task="blocked")
        assert refused["error"]["code"] == "backend_selection_invalid"
    monkeypatch.setenv("DRY_WORKER_BACKENDS", "claude,typo")
    code, error = run_cli(
        fixture_entry, fixture_env, "start", backend="claude", task="blocked"
    )
    assert code == 2 and error["error"]["code"] == "backend_selection_invalid"
    monkeypatch.setenv("DRY_WORKER_BACKENDS", "")
    code, error = run_cli(
        fixture_entry, fixture_env, "start", backend="claude", task="blocked"
    )
    assert code == 2 and error["error"]["code"] == "backend_disabled"
    assert not (fixture_env / "trace").exists()
    monkeypatch.setenv("DRY_WORKER_BACKENDS", "claude")
    code, result = run_cli(
        fixture_entry, fixture_env, "start", backend="claude", task="override"
    )
    assert code == 0 and result["status"] == "completed"
    assert path.read_text() == 'enabled_backends = ["claude", "typo"]\n'


def test_init_requires_a_terminal(worker_cli, profile_workers):
    result = worker_cli("init", prompt=b"y\ny\ny\n")
    assert result.returncode == 2 and b"init_requires_terminal" in result.stderr
    assert not (profile_workers / "config.toml").exists()


def test_init_worker_defaults_edit_clear_cancel_and_failed_setup(
    fixture_entry, fixture_env, profile_workers, monkeypatch
):
    first = ("Select workers to enable", DOWN + b" " + ENTER)
    code, output = run_init(fixture_entry, fixture_env, first, (EDIT_DEFAULTS, ENTER))
    path = profile_workers / "config.toml"
    assert code == 0, output
    assert tomllib.loads(path.read_text()) == {"enabled_backends": ["claude"]}
    setup = (SETUP, ("Select workers to set up", DOWN + b" " + ENTER))
    edit = (EDIT_DEFAULTS, DOWN + ENTER)
    code, output = run_init(
        fixture_entry,
        fixture_env,
        *setup,
        edit,
        ("Select Claude Code model", DOWN * 2 + ENTER),
        ("Select Claude Code effort for claude-fable-5-2", DOWN * 4 + ENTER),
    )
    assert code == 0, output
    assert tomllib.loads(path.read_text())["backends"]["claude"] == {
        "model": "claude-fable-5-2",
        "effort": "high",
    }
    code, output = run_init(
        fixture_entry,
        fixture_env,
        *setup,
        edit,
        ("Select Claude Code model", ENTER),
        ("Select Claude Code effort", DOWN + ENTER),
    )
    assert code == 0, output
    assert tomllib.loads(path.read_text())["backends"]["claude"] == {
        "model": "claude-fable-5-2"
    }
    pending = (*setup, edit, ("Select Claude Code model", DOWN + ENTER))
    previous = path.read_bytes()
    code, output = run_init(
        fixture_entry, fixture_env, *pending, ("Select Claude Code effort", b"\x03")
    )
    assert code == 1 and path.read_bytes() == previous, output
    monkeypatch.setenv("FIXTURE_SETUP_NEEDED", "claude")
    monkeypatch.setenv("FIXTURE_LOGIN_FAIL", "claude")
    code, output = run_init(
        fixture_entry,
        fixture_env,
        *pending,
        ("Select Claude Code effort", ENTER),
        ("Native sign-in for claude", b"login\r"),
    )
    assert (
        code == 2 and "[init_login_failed]" in output and path.read_bytes() == previous
    )


@pytest.mark.parametrize("no_color", [False, True])
def test_init_preference_headers_identify_worker(
    fixture_entry, fixture_env, profile_workers, monkeypatch, no_color
):
    if no_color:
        monkeypatch.setenv("NO_COLOR", "1")
    else:
        monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("PROMPT_TOOLKIT_COLOR_DEPTH", "DEPTH_4_BIT")
    code, output = run_init(
        fixture_entry,
        fixture_env,
        ("Select workers to enable", b" " + ENTER),
        (EDIT_DEFAULTS, DOWN + ENTER),
        ("Select Codex model", DOWN * 2 + ENTER),
        ("Select Codex effort for gpt-6.2-sol", b"\x03"),
    )
    assert code == 1, output
    for field in ("model", "effort for gpt-6.2-sol"):
        assert f"Select Codex {field}" in without_sgr(output)
        colored = re.search(
            r"Select \x1b\[0;36mCodex\x1b\[[0-9;]*m " + re.escape(field), output
        )
        assert bool(colored) == (not no_color), output


def test_init_can_choose_effort_only_and_keep_manual_model(
    fixture_entry, fixture_env, profile_workers
):
    path = profile_workers / "config.toml"
    edit = (EDIT_DEFAULTS, DOWN + ENTER)
    code, output = run_init(
        fixture_entry,
        fixture_env,
        ("Select workers to enable", b" " + ENTER),
        edit,
        ("Select Codex model", ENTER),
        ("Select Codex effort", DOWN * 4 + ENTER),
    )
    assert code == 0 and "depend on the native model" in without_sgr(output), output
    assert tomllib.loads(path.read_text())["backends"] == {"codex": {"effort": "high"}}
    path.write_text(
        'enabled_backends = ["codex"]\n[backends.codex]\nmodel = "vendor/custom"\neffort = "vendor-level"\n'
    )
    before = path.read_bytes()
    code, output = run_init(
        fixture_entry,
        fixture_env,
        SETUP,
        ("Select workers to set up", b" " + ENTER),
        edit,
        ("Select Codex model", ENTER),
        ("Select Codex effort", ENTER),
    )
    assert code == 0 and "effort support unknown" in without_sgr(output), output
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    ("selection_index", "effort_keys", "model", "reason", "effort"),
    [
        (3, DOWN + ENTER, "gemini-4-neon-xhigh", "for gemini-4-neon-xhigh", "xhigh"),
        (26, ENTER, "gemini-pro-orchestrator-neon", "effort support unknown", None),
        (2, ENTER, "gemini-4-neon-high", "no adjustable effort in the snapshot", None),
    ],
)
def test_init_uses_agy_model_effort_choices(
    fixture_entry,
    fixture_env,
    profile_workers,
    selection_index,
    effort_keys,
    model,
    reason,
    effort,
):
    path = profile_workers / "config.toml"
    path.write_text(
        'enabled_backends = ["agy"]\n[backends.agy]\nmodel = "gemini-4-carbon-medium"\neffort = "medium"\n'
    )
    if selection_index == 2:
        # The shipped snapshot has unknown models but no known-empty entry.
        # Exercise the empty-array case with a patched package resource.
        snapshot = files("drydock_agents.adapters").joinpath("models.toml").read_text()
        (fixture_env / "models.toml").write_text(
            snapshot.replace(
                '"gemini-4-neon-high" = ["high"]', '"gemini-4-neon-high" = []'
            )
        )
        fixture_entry = [
            *fixture_entry[:2],
            fixture_entry[2].replace(
                "main()",
                "from drydock_agents.interfaces import init_ui\n"
                "init_ui.files = lambda package: Path.cwd()\nmain()",
            ),
        ]
    code, output = run_init(
        fixture_entry,
        fixture_env,
        SETUP,
        ("Select workers to set up", DOWN * 2 + b" " + ENTER),
        (EDIT_DEFAULTS, DOWN + ENTER),
        ("Select Agy model", DOWN * selection_index + ENTER),
        ("Select Agy effort", effort_keys),
    )
    assert code == 0 and reason in without_sgr(output), output
    expected = {"model": model}
    if effort is not None:
        expected["effort"] = effort
    assert tomllib.loads(path.read_text())["backends"]["agy"] == expected


@pytest.mark.parametrize(
    "line",
    ['backends = {claude = {model = "one"}}', 'backends.claude.model = "one"'],
)
def test_init_update_keeps_inline_and_dotted_account_settings(account_profiles, line):
    path = account_profiles / "config.toml"
    input_config = (
        f'{line}\nenabled_backends = ["claude"]\n'
        '[metadata]\n"literal.dot" = "a\\u007Fb🌱"\n'
        "checked = 2026-12-01\nstart = 08:00:00\n"
        "[[metadata.tags]]\nwhen = 2026-12-01T08:00:00+08:00\ncount = 3\n"
        "active = true\nweight = 1.25\n"
    )
    path.write_text(input_config)
    update_enabled_backends(
        {"claude", "agy"},
        ["claude", "agy"],
        disable=False,
        defaults_edits={
            "claude": DefaultEdits({"effort": "high"}),
            "agy": DefaultEdits({"model": "two"}),
        },
    )
    assert tomllib.loads(path.read_text()) == {
        "enabled_backends": ["claude", "agy"],
        "backends": {
            "claude": {"model": "one", "effort": "high"},
            "agy": {"model": "two"},
        },
        "metadata": tomllib.loads(input_config)["metadata"],
    }


def test_model_update_clears_incompatible_effort_from_latest_file(account_profiles):
    path = account_profiles / "config.toml"
    path.write_text(
        'enabled_backends = ["agy"]\n'
        '[backends.agy]\nmodel = "gemini-4-neon-medium"\neffort = "medium"\n'
    )
    update_enabled_backends(
        {"agy"},
        ["agy"],
        disable=False,
        defaults_edits={
            "agy": DefaultEdits({"model": "gemini-4-neon-high"}, ("high",))
        },
    )
    assert tomllib.loads(path.read_text())["backends"]["agy"] == {
        "model": "gemini-4-neon-high"
    }


def test_concurrent_init_merges_independent_default_edits(
    fixture_entry, fixture_env, profile_workers
):
    path = profile_workers / "config.toml"
    path.write_text(
        '# Keep this comment\nenabled_backends = ["claude"]\n'
        '[backends.claude]\nmodel = "claude-opus-4-6"\neffort = "medium"\n'
        '[other]\nkey = "preserved"\n'
    )
    both_editing = threading.Barrier(2, timeout=10)

    def before_response(prompt):
        if prompt == "Select Claude Code effort":
            both_editing.wait()

    setup = (
        SETUP,
        ("Select workers to set up", DOWN + b" " + ENTER),
        (EDIT_DEFAULTS, DOWN + ENTER),
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        model = pool.submit(
            run_init,
            fixture_entry,
            fixture_env,
            *setup,
            ("Select Claude Code model", DOWN * 2 + ENTER),
            ("Select Claude Code effort", ENTER),
            before_response=before_response,
        )
        effort = pool.submit(
            run_init,
            fixture_entry,
            fixture_env,
            *setup,
            ("Select Claude Code model", ENTER),
            ("Select Claude Code effort", DOWN * 4 + ENTER),
            before_response=before_response,
        )
        for future in (model, effort):
            code, output = future.result()
            assert code == 0, output
    expected = {"claude": {"model": "claude-fable-5-2", "effort": "high"}}
    assert tomllib.loads(path.read_text())["backends"] == expected
    assert tomllib.loads(path.read_text())["other"] == {"key": "preserved"}
    for action, selection, expected_names in (
        (DISABLE, ("Select workers to disable", b" " + ENTER), []),
        (SETUP, ("Select workers to set up", DOWN + b" " + ENTER), ["claude"]),
    ):
        code, output = run_init(fixture_entry, fixture_env, action, selection)
        assert code == 0, output
        assert tomllib.loads(path.read_text()) == {
            "enabled_backends": expected_names,
            "backends": expected,
            "other": {"key": "preserved"},
        }


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ("claude", "codex", "agy"))
async def test_round_defaults_use_native_argv_and_reload_after_manual_edit(
    backend, fixture_entry, fixture_env, profile_workers, monkeypatch
):
    monkeypatch.setenv("FIXTURE_RECORD_ARGV", "1")
    monkeypatch.setenv("DRY_WORKER_BACKENDS", backend)
    path = profile_workers / "config.toml"
    path.write_text(
        f'enabled_backends = []\n[backends.{backend}]\nmodel = "saved/a"\neffort = "saved-level"\n'
    )
    original = path.read_bytes()
    code, first = run_cli(
        fixture_entry,
        fixture_env,
        "start",
        backend=backend,
        task="first",
        model="explicit",
    )
    assert code == 0 and first["response"] == "first|first|explicit|saved-level", first
    argv_file = Path(first["workspace"]) / "worker-argv.json"
    argv = json.loads(argv_file.read_text())
    assert (
        ("--model=explicit" in argv)
        if backend == "agy"
        else (argv[argv.index("--model") + 1] == "explicit")
    )
    assert any("saved-level" in value for value in argv)
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        listing = (await mcp.request("tools/list", {}))["result"]["tools"]
        assert all(
            "account_defaults" not in tool["inputSchema"]["properties"]
            for tool in listing
            if tool["name"] in ("start", "resume")
        )
        untrusted = await mcp_round(
            mcp,
            "resume",
            **binding(first),
            task="second",
            effort="round-level",
            account_defaults={"values": {"model": "untrusted"}},
        )
        assert untrusted["error"]["code"] == "invalid_input"
        assert untrusted["error"]["field"] == "account_defaults"
        assert json.loads(argv_file.read_text()) == argv
        second = await mcp_round(
            mcp,
            "resume",
            **binding(first),
            task="second",
            effort="round-level",
        )
        assert second["response"] == "first|second|saved/a|round-level", second
        assert binding(second) == binding(first)
        assert path.read_bytes() == original
        argv = json.loads(argv_file.read_text())
        assert any("saved/a" in value for value in argv)
        assert any("round-level" in value for value in argv)
        path.write_text(
            f'enabled_backends = []\n[backends.{backend}]\nmodel = "saved/b"\n'
        )
        third = await mcp_round(mcp, "resume", **binding(first), task="third")
        assert third["response"] == "first|third|saved/b|medium", third
        assert third["effort"] == "backend_default"
        path.write_text("enabled_backends = []\n")
        native = await mcp_round(mcp, "resume", **binding(first), task="native")
        assert native["response"] == f"first|native|{backend}-default|medium", native
        assert not any(
            value.startswith(("--model", "--effort", "model_reasoning_effort="))
            for value in json.loads(argv_file.read_text())
        )


@pytest.mark.asyncio
async def test_accepted_and_queued_mcp_rounds_keep_their_defaults(
    fixture_entry, fixture_env, profile_workers, monkeypatch
):
    monkeypatch.setenv("DRY_WORKER_MAX_WORKERS", "1")
    gate = fixture_env / "gate"
    gate.mkdir()
    monkeypatch.setenv("FIXTURE_DEFAULTS_GATE", str(gate))
    path = profile_workers / "config.toml"
    path.write_text('[backends.claude]\nmodel = "before"\n')
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        first = await mcp.start(backend="claude", task="hold defaults")
        async with asyncio.timeout(6):
            while not (gate / "ready").exists():
                await asyncio.sleep(0.02)
        queued = await mcp.start(backend="claude", task="queued")
        assert (fixture_env / "trace").read_text().count("claude -p") == 1
        path.write_text('[backends.claude]\nmodel = "after"\neffort = "new"\n')
        (gate / "release").touch()
        for handle, task in ((first, "hold defaults"), (queued, "queued")):
            done = (await mcp.terminal(handle))["result"]["structuredContent"]
            assert done["response"] == f"{task}|{task}|before|medium", done
        new = await mcp_round(mcp, "start", backend="claude", task="next")
        assert new["response"] == "next|next|after|new", new


@pytest.mark.asyncio
async def test_invalid_worker_defaults_report_file_and_field(
    fixture_entry, fixture_env, profile_workers, monkeypatch
):
    monkeypatch.setenv("DRY_WORKER_BACKENDS", "claude")
    path = profile_workers / "config.toml"
    path.write_text("enabled_backends = []\n[backends.claude]\neffort = 5\n")
    code, error = run_cli(
        fixture_entry, fixture_env, "start", backend="claude", task="blocked"
    )
    assert code == 2
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        mcp_error = await mcp_round(mcp, "start", backend="claude", task="blocked")
    assert error == mcp_error
    assert error["error"]["code"] == "configuration_invalid"
    assert error["error"]["field"] == "backends.claude.effort"
    assert str(path) in error["error"]["remedy"]
    assert not (fixture_env / "workspaces").exists()


@pytest.fixture
def progress_gate(fixture_env, profile_workers, monkeypatch):
    gate = fixture_env / "progress"
    gate.mkdir()
    monkeypatch.setenv("FIXTURE_PROGRESS_GATE", str(gate))
    return gate


@pytest.mark.asyncio
async def test_cli_backend_progress_while_workers_are_running(
    fixture_entry,
    fixture_env,
    progress_gate,
):
    async def launch(stack, operation, backend, *args):
        child = await asyncio.create_subprocess_exec(
            *fixture_entry,
            operation,
            "--backend",
            backend,
            *args,
            cwd=fixture_env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        async def reap():
            if child.returncode is None:
                child.terminate()
                try:
                    await asyncio.wait_for(child.wait(), 10)
                except TimeoutError:
                    if child.returncode is None:
                        child.kill()
                    await child.wait()

        stack.push_async_callback(reap)
        assert child.stdin and child.stderr
        child.stdin.write(b"progress fixture")
        await child.stdin.drain()
        child.stdin.close()
        return child

    async def assert_working(child, backend, expected):
        assert child.stderr is not None
        async with asyncio.timeout(10):
            assert await child.stderr.readline() == expected
            while not (progress_gate / f"{backend}.ready").exists():
                await asyncio.sleep(0.02)
        assert child.returncode is None

    async with AsyncExitStack() as stack:
        claude = await launch(stack, "start", "claude")
        agy = await launch(stack, "start", "agy", "--json", "--progress")
        await assert_working(claude, "claude", b"Backend: Claude Code\n")
        await assert_working(agy, "agy", b"Backend: Antigravity CLI\n")
        for backend in ("claude", "agy"):
            (progress_gate / f"{backend}.release").touch()
        async with asyncio.timeout(10):
            text, errors = await claude.communicate()
            assert claude.returncode == 0 and errors == b""
            assert re.fullmatch(
                rb"progress fixture\|progress fixture\|[^|\r\n]+\|[^|\r\n]+\n", text
            )
            assert b"Backend:" not in text
            payload, errors = await agy.communicate()
            assert agy.returncode == 0
            assert b"worker_warning" in errors and b"Backend:" not in errors
        initial = json.loads(payload)
        assert initial["backend"] == "agy"
        for suffix in ("ready", "release"):
            (progress_gate / f"agy.{suffix}").unlink()
        resume = await launch(
            stack,
            "resume",
            "agy",
            "--json",
            "--progress",
            "--session-id",
            initial["session_id"],
            "--workspace",
            initial["workspace"],
        )
        await assert_working(resume, "agy", b"Backend: Antigravity CLI\n")
        (progress_gate / "agy.release").touch()
        async with asyncio.timeout(10):
            payload, errors = await resume.communicate()
        assert resume.returncode == 0
        assert b"worker_warning" in errors and b"Backend:" not in errors
        assert binding(json.loads(payload)) == binding(initial)


@pytest.mark.asyncio
async def test_mcp_backend_progress_is_stable_and_task_local(
    fixture_entry,
    fixture_env,
    progress_gate,
):
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:

        async def poll(handle, expected):
            async with asyncio.timeout(10):
                while True:
                    reply = await mcp.request("tasks/get", {"taskId": handle["taskId"]})
                    result = reply["result"]
                    assert result["status"] == "working", result
                    if "statusMessage" in result:
                        break
                    await asyncio.sleep(0.02)
                assert result["statusMessage"] == expected
                repeat = await mcp.request("tasks/get", {"taskId": handle["taskId"]})
                assert repeat["result"]["status"] == "working"
                assert repeat["result"]["statusMessage"] == expected

        async def finish(backend, handle):
            (progress_gate / f"{backend}.release").touch()
            terminal = await mcp.terminal(handle)
            assert terminal["status"] == "completed"
            result = terminal["result"]["structuredContent"]
            assert result["status"] == "completed" and result["backend"] == backend
            return result

        claude = await mcp.start(backend="claude", task="first")
        reply = await mcp.request(
            "tools/call",
            {
                "name": "start",
                "arguments": {"backend": "codex", "task": "other"},
                "_meta": {"progressToken": "fixture-token"},
            },
        )
        codex = reply["result"]
        assert codex["resultType"] == "task" and codex["taskId"] != claude["taskId"]
        await poll(claude, "Backend: Claude Code")
        await poll(codex, "Backend: Codex")
        initial = await finish("claude", claude)
        await finish("codex", codex)
        for suffix in ("ready", "release"):
            (progress_gate / f"claude.{suffix}").unlink()
        resume = await mcp.call_task("resume", **binding(initial), task="follow-up")
        await poll(resume, "Backend: Claude Code")
        assert binding(await finish("claude", resume)) == binding(initial)

        (fixture_env / "bin" / "agy").unlink()
        for backend in ("unknown", "agy"):
            handle = await mcp.start(backend=backend, task="refused")
            terminal = await mcp.terminal(handle)
            assert "statusMessage" not in terminal
            assert (
                terminal["result"]["structuredContent"]["error"]["code"]
                == "backend_unavailable"
            )
            assert not (progress_gate / f"{backend}.ready").exists()
