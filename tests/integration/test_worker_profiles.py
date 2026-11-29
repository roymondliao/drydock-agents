import asyncio
import errno
import json
import os
import pty
import select
import shlex
import signal
import subprocess
import sys
import time
import tomllib

import pytest
from tasks_stdio import mcp_stdio

from drydock_agents.adapters import BACKENDS
from drydock_agents.core.runner import Runner
from drydock_agents.core.schemas import StartRequest, Status
from drydock_agents.core.settings import Settings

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
if args == {"claude": ["auth", "login"], "codex": ["login"], "agy": []}[backend]:
    assert all(os.isatty(n) for n in (0, 1, 2)) and Path.cwd() == profile
    with open(os.environ["FIXTURE_TRACE"], "a") as trace:
        trace.write(backend + " interactive-login\n")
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
    prompt = json.loads(encoded)["message"]["content"]
    rules = json.loads(Path(args[args.index("--settings")+1]).read_text())
    assert "command(deny-fixture)" in rules["permissions"]["deny"]
else:
    prompt = sys.stdin.read()
if not resume:
    original = prompt
    saved.write_text(json.dumps([session, prompt]))
if barrier := os.environ.get("FIXTURE_PROFILE_BARRIER"):
    barrier = Path(barrier)
    (barrier / backend).touch()
    deadline = time.monotonic() + 5
    while len(list(barrier.iterdir())) < 2:
        assert time.monotonic() < deadline, "worker did not overlap the other backend"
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
    print(json.dumps({"type": "result", "subtype": "success", "session_id": session, "result": answer}))
elif backend == "codex":
    print(json.dumps({"type":"thread.started","thread_id":session}))
    print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":answer}}))
    print(json.dumps({"type":"turn.completed"}))
else:
    print(json.dumps({"event":"result","result":{"status":"SUCCESS","conversation_id":session,"response":answer}}))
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


def run_init(fixture_entry, cwd, answers):
    master, terminal = pty.openpty()
    try:
        with subprocess.Popen(
            [*fixture_entry, "init"],
            cwd=cwd,
            stdin=terminal,
            stdout=terminal,
            stderr=terminal,
        ) as process:
            os.close(terminal)
            terminal = None
            output = bytearray()
            deadline = time.monotonic() + 15
            try:
                if answers is not None:
                    os.write(master, answers.encode())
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
                    if answers is None and b"Enable codex" in output:
                        process.send_signal(signal.SIGINT)
                        answers = ""
                return process.wait(timeout=2), output.decode(errors="replace")
            finally:
                if process.poll() is None:
                    process.kill()
    finally:
        os.close(master)
        if terminal is not None:
            os.close(terminal)


async def mcp_round(mcp, operation, **request):
    handle = await mcp.call_task(operation, **request)
    return (await mcp.terminal(handle))["result"]["structuredContent"]


async def mcp_backends(mcp):
    reply = await mcp.request("tools/call", {"name": "list_backends", "arguments": {}})
    return {
        info["backend"]: info for info in reply["result"]["structuredContent"]["result"]
    }


def test_init_uses_terminal_defaults_and_preserves_selection_on_abort(
    fixture_entry, fixture_env, profile_workers, monkeypatch
):
    path = profile_workers / "config.toml"
    monkeypatch.setenv("FIXTURE_SETUP_NEEDED", "claude,codex,agy")
    monkeypatch.setenv("DRY_WORKER_BACKENDS", "codex")
    code, output = run_init(fixture_entry, fixture_env, "\ny\nn\nlogin\nlogin\n")
    assert code == 0, output
    assert "takes precedence" in output
    assert tomllib.loads(path.read_text()) == {"enabled_backends": ["codex", "claude"]}
    assert path.stat().st_mode & 0o777 == 0o600
    monkeypatch.delenv("DRY_WORKER_BACKENDS")
    initial = path.read_bytes()
    code, output = run_init(fixture_entry, fixture_env, "\n\n\n")
    assert code == 0, output
    assert path.read_bytes() == initial
    trace = fixture_env / "trace"
    assert trace.read_text().count("interactive-login") == 2

    code, output = run_init(fixture_entry, fixture_env, "n\nn\ny\ncancel\n")
    assert code == 1, output
    assert path.read_bytes() == initial
    assert trace.read_text().count("interactive-login") == 2
    code, output = run_init(fixture_entry, fixture_env, None)
    assert code == 1, output
    assert path.read_bytes() == initial

    monkeypatch.setenv("FIXTURE_LOGIN_FAIL", "agy")
    code, output = run_init(fixture_entry, fixture_env, "n\nn\ny\nlogin\n")
    assert code == 2 and "[init_login_failed]" in output, output
    assert path.read_bytes() == initial
    code, output = run_init(fixture_entry, fixture_env, "n\nn\nn\n")
    assert code == 0, output
    assert tomllib.loads(path.read_text()) == {"enabled_backends": []}
    assert all(
        (profile_workers / name / "fixture-auth").exists()
        for name in ("claude", "codex")
    )


def test_init_can_skip_login_for_callable_offline_codex(
    fixture_entry, fixture_env, profile_workers, monkeypatch
):
    monkeypatch.setenv("FIXTURE_SETUP_NEEDED", "codex")
    code, output = run_init(fixture_entry, fixture_env, "y\nn\nn\nskip\n")
    assert code == 0 and "Skipped native sign-in" in output, output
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
    code, output = run_init(fixture_entry, fixture_env, "y\ny\nn\n")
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
        code, output = run_init(fixture_entry, fixture_env, "\nn\n\n")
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
        code, output = run_init(fixture_entry, fixture_env, "\ny\n\n")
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
