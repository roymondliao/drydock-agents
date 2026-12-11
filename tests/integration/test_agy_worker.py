import asyncio
import json
import os
import signal
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from tasks_stdio import mcp_stdio

from drydock_agents.adapters import BACKENDS
from drydock_agents.adapters.agy import hooks as agy_hooks
from drydock_agents.adapters.agy.hooks import install_web_hook
from drydock_agents.core.runner import Runner
from drydock_agents.core.schemas import ResumeRequest, Status
from drydock_agents.core.settings import Settings

SESSION = "91fbb07b-3637-4e72-91f9-46402592b91e"
OTHER = "91fbb07b-3637-4e72-91f9-46402592b91f"
PROMPT = "  第一行 🌱\r\n\nlast line  \n"

AGY_FIXTURE = r"""
import json
import os
import signal
import sys
import time
from pathlib import Path

if "--version" in sys.argv:
    print("1.5.28")
    raise SystemExit(0)
policy = json.loads(os.getenv("AGY_FIXTURE_POLICY", "{}"))
if "-p" in sys.argv:
    assert sys.argv[sys.argv.index("-p") + 1] == "/permissions"
    print(json.dumps({"status": "SUCCESS", "command": {"name": "permissions", "data": {
        "permissions": [{"scope": "global", **policy}],
    }}}))
    raise SystemExit(0)
session = "91fbb07b-3637-4e72-91f9-46402592b91e"
resume = "--conversation" in sys.argv
if os.getenv("AGY_FIXTURE_HOLD_INIT"):
    Path("startup.pid").write_text(str(os.getpid()))
    time.sleep(60)
if resume and sys.argv[sys.argv.index("--conversation") + 1] != session:
    print("warning: conversation not found", file=sys.stderr)
init = {"event": "init", "conversation_id": session,
        "init": {"tools": [f"synthetic_tool_{index:05d}" for index in range(4500)]}}
step = {"event": "step_update", "step_update":
        {"state": "ACTIVE", "step_type": "agent_response", "text_delta": "partial"}}
sys.stdout.write(json.dumps(init) + "\n" + json.dumps(step) + "\n")
sys.stdout.flush()
line = sys.stdin.readline()
if not line:
    raise SystemExit(0)
prompt = json.loads(json.loads(line)["message"]["content"])["task"]
Path("resume.txt" if resume else "start.txt").write_bytes(prompt.encode())
assert not sys.stdin.read()
settings = Path(sys.argv[sys.argv.index("--settings") + 1])
assert settings.stat().st_mode & 0o077 == 0
overridden = json.loads(settings.read_text())["permissions"]
assert set(overridden) == {"deny"}
assert set(policy.get("deny", [])) <= set(overridden["deny"])
if os.getenv("AGY_FIXTURE_CRASH"):
    os.kill(os.getpid(), signal.SIGKILL)
if prompt == "inspect selected URL policy":
    states = ("deny", "ask", "allow")
    effective = policy | overridden
    prompt = next(state for state in states if "read_url(*)" in effective.get(state, []))
print(json.dumps({"event": "result", "result": {
    "status": "SUCCESS", "conversation_id": session, "response": {"answer": prompt, "artifacts": []},
}}))
"""


@pytest.fixture
def fake_agy(fixture_env, account_profiles, monkeypatch):
    install_web_hook(account_profiles / "agy")
    monkeypatch.setenv("FIXTURE_AGY_WEB_HOOK_PLATFORM", "darwin")
    monkeypatch.setattr(agy_hooks, "sys", SimpleNamespace(platform="darwin"))
    path = fixture_env / "bin/agy"
    path.write_text(f"#!{sys.executable}\n" + AGY_FIXTURE)
    path.chmod(0o700)
    return fixture_env


@pytest.mark.parametrize("native_url", ["allow", "ask", "deny"])
def test_agy_web_uses_native_url_policy_but_dry_resume_denies(
    fake_agy, worker_cli, monkeypatch, native_url
):
    policy = {
        "deny": ["command(printf)"],
        "ask": ["command(echo)"],
        "allow": ["command(pwd)"],
    }
    policy[native_url].append("read_url(*)")
    monkeypatch.setenv("AGY_FIXTURE_POLICY", json.dumps(policy))
    prompt = b"inspect selected URL policy"
    cli = worker_cli("start", "--backend", "agy", "--web", "--json", prompt=prompt)
    assert cli.returncode == 0, cli.stderr
    first = json.loads(cli.stdout)
    assert first["response"]["answer"] == native_url
    resumed = worker_cli(
        "resume",
        "--backend",
        "agy",
        "--session-id",
        first["session_id"],
        "--workspace",
        first["workspace"],
        "--json",
        prompt=prompt,
    )
    assert resumed.returncode == 0, resumed.stderr
    assert json.loads(resumed.stdout)["response"]["answer"] == "deny"


@pytest.mark.asyncio
async def test_agy_large_init_cross_entry_and_wrong_id_never_receives_prompt(
    fake_agy, fixture_entry, worker_cli
):
    started = worker_cli("start", "--backend", "agy", "--json", prompt=PROMPT.encode())
    assert started.returncode == 0, started.stderr
    first = json.loads(started.stdout)
    workspace = Path(first["workspace"])
    assert first["response"]["answer"] == PROMPT and first["session_id"] == SESSION
    assert (workspace / "start.txt").read_bytes() == PROMPT.encode()
    binding = {"backend": "agy", "workspace": str(workspace)}
    async with mcp_stdio(fixture_entry, fake_agy) as mcp:
        missing = await mcp.call_task(
            "resume", **binding, session_id=OTHER, task="never send"
        )
        failed = (await mcp.terminal(missing))["result"]["structuredContent"]
        assert failed["error"]["code"] == "session_unavailable"
        assert failed["session_id"] is None and not (workspace / "resume.txt").exists()

        handle = await mcp.call_task(
            "resume", **binding, session_id=SESSION, task=PROMPT, web=True
        )
        second = (await mcp.terminal(handle))["result"]["structuredContent"]
        assert second["response"]["answer"] == PROMPT
        assert second["session_id"] == SESSION and second["workspace"] == str(workspace)
        assert second["request"]["permissions"]["web_url_access"] == "native"
        assert (workspace / "resume.txt").read_bytes() == PROMPT.encode()


@pytest.mark.asyncio
async def test_agy_tasks_cancel_reaps_worker_waiting_for_init(
    fake_agy, fixture_entry, monkeypatch, wait_for_child
):
    workspace = fake_agy / "workspaces/isolated"
    workspace.parent.mkdir(mode=0o700)
    workspace.mkdir(mode=0o700)
    monkeypatch.setenv("AGY_FIXTURE_HOLD_INIT", "1")
    async with mcp_stdio(fixture_entry, fake_agy) as mcp:
        handle = await mcp.call_task(
            "resume",
            backend="agy",
            session_id=SESSION,
            workspace=str(workspace),
            task="never send",
        )
        pid = await wait_for_child(workspace / "startup.pid")
        cancelled = await mcp.request("tasks/cancel", {"taskId": handle["taskId"]})
        assert "error" not in cancelled
        assert (await mcp.terminal(handle))["status"] == "cancelled"
        # Tasks can report cancellation while the worker is still being reaped.
        try:
            async with asyncio.timeout(5):
                while True:
                    try:
                        os.kill(pid, 0)
                    except ProcessLookupError:
                        break
                    await asyncio.sleep(0.05)
        except TimeoutError:
            pytest.fail(
                f"agy worker PID {pid} still exists 5 seconds after cancellation"
            )


def test_agy_native_fixture_crash_retains_partial_and_confirmed_binding(
    fake_agy, worker_cli, monkeypatch
):
    first = worker_cli("start", "--backend", "agy", "--json", prompt=PROMPT.encode())
    assert first.returncode == 0
    binding = json.loads(first.stdout)
    monkeypatch.setenv("AGY_FIXTURE_CRASH", "1")
    crashed = worker_cli(
        "resume",
        "--backend",
        "agy",
        "--json",
        "--session-id",
        binding["session_id"],
        "--workspace",
        binding["workspace"],
        prompt=PROMPT.encode(),
    )
    assert crashed.returncode == 1
    result = json.loads(crashed.stdout)
    assert result["metadata"]["exit_signal"] == signal.SIGKILL
    assert (
        result["session_id"] == SESSION
        and result["response"] is None
        and result["error"]["raw_output"] == "partial"
    )
    assert result["error"]["code"] == "worker_failed"


@pytest.mark.asyncio
async def test_agy_timeout_while_waiting_for_init_reaps_and_keeps_exit_signal(
    fake_agy, monkeypatch, assert_reaped
):
    workspace = fake_agy / "workspaces/isolated"
    workspace.parent.mkdir(mode=0o700)
    workspace.mkdir(mode=0o700)
    monkeypatch.setenv("AGY_FIXTURE_HOLD_INIT", "1")
    runner = Runner(Settings(workspace_root=workspace.parent), BACKENDS, "cli")
    request = ResumeRequest.model_construct(
        backend="agy",
        session_id=SESSION,
        workspace=str(workspace),
        task="never send",
        timeout_s=2,
    )
    result = await runner.run(request)
    assert result.status == Status.TIMED_OUT and result.exit_signal == signal.SIGTERM
    assert_reaped(int((workspace / "startup.pid").read_text()))
    assert not (workspace / "resume.txt").exists()
