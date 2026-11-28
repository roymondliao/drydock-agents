import asyncio
import json
import shlex
import subprocess
import sys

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
if args[:2] == ["auth", "status"]:
    print(json.dumps({"loggedIn": not expired}))
    raise SystemExit(int(expired))
if args[:2] == ["mcp", "list"]:
    print("[]")
    raise SystemExit(0)
if args[:2] == ["-p", "/permissions"]:
    if expired:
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
defaults = json.loads((profile / "fixture-defaults.json").read_text())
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
