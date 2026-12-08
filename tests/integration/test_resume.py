import asyncio
import os
import json
from pathlib import Path
from uuid import uuid4

import pytest
from tasks_stdio import TASKS, mcp_stdio

FIRST = "預算只有三千元，第二個方案是紙船市集。"
FOLLOWUP = "  第二個做法下雨怎麼辦？ 🌧️\r\n"


def cli_resume(worker_cli, prior, *options, task=FOLLOWUP):
    return worker_cli(
        "resume",
        "--backend",
        "claude",
        "--session-id",
        prior["session_id"],
        "--workspace",
        prior["workspace"],
        "--json",
        *options,
        prompt=task.encode(),
    )


@pytest.fixture
def initial(worker_cli, monkeypatch):
    monkeypatch.setenv("FIXTURE_SESSION_CONTINUATION", "1")
    process = worker_cli(
        "start",
        "--backend",
        "claude",
        "--web",
        "--model",
        "mock",
        "--effort",
        "high",
        "--json",
        prompt=FIRST.encode(),
    )
    assert process.returncode == 0, process.stderr
    return json.loads(process.stdout)


def test_cli_resume_round_settings_and_artifact(
    worker_cli, initial, fixture_env, monkeypatch
):
    monkeypatch.setenv("FIXTURE_CAPTURE_RESUME", "1")
    workspace = Path(initial["workspace"])
    expected_response = FIRST + "\n追問：" + FOLLOWUP
    for web in (False, True):
        options = (
            (
                "--web",
                "--effort",
                "medium",
                "--model",
                "explicit",
                "--timeout-s",
                "1200",
            )
            if web
            else ()
        )
        cli = cli_resume(worker_cli, initial, *options)
        assert cli.returncode == 0, cli.stderr
        result = json.loads(cli.stdout)
        assert result["workspace"] == initial["workspace"]
        assert result["session_id"] == initial["session_id"]
        assert "round" not in initial and "round" not in result
        assert (
            result["response"]["answer"] == expected_response
            and result["metadata"]["exit_code"] == 0
        )
        assert result["request"]["permissions"]["web"] == web
        argv = json.loads((workspace / "resume-argv.json").read_text())
        assert argv[argv.index("--resume") + 1] == initial["session_id"]
        assert "--safe-mode" in argv and "Edit(/**)" in argv
        for rule in ("WebFetch", "WebSearch", "Bash(curl *)", "Bash(wget *)"):
            assert (rule in argv) is web
        if web:
            assert argv[argv.index("--model") + 1] == "explicit"
            assert argv[argv.index("--effort") + 1] == "medium"
            assert result["request"]["timeout_s"] == 1200
        else:
            assert "--model" not in argv and "--effort" not in argv
            assert result["request"]["timeout_s"] == 900
    assert (workspace / "received.txt").read_text() == FIRST
    assert list((fixture_env / "workspaces").iterdir()) == [workspace]


def test_resume_refuses_owner_only_workspace_without_search_permission(
    worker_cli, initial, fixture_env, monkeypatch
):
    workspace = Path(initial["workspace"])
    launches = fixture_env / "resume-launches"
    monkeypatch.setenv("FIXTURE_RESUME_LAUNCH_LOG", str(launches))
    workspace.chmod(0o600)
    try:
        assert not os.access(workspace, os.X_OK)
        cli = cli_resume(worker_cli, initial)
        assert cli.returncode == 1, cli.stderr
        result = json.loads(cli.stdout)
        assert result["error"]["code"] == "workspace_unavailable"
        assert result["error"]["field"] == "workspace"
        assert "No worker was started" in result["error"]["message"]
        assert (
            result["metadata"]["exit_code"] is None
            and result["metadata"]["exit_signal"] is None
        )
        assert not launches.exists()
    finally:
        workspace.chmod(0o700)
    assert (workspace / "received.txt").read_text() == FIRST


@pytest.mark.parametrize(
    "kind, code",
    [
        ("unknown", "session_unavailable"),
        ("mismatch", "session_unavailable"),
        ("missing-id", "session_unavailable"),
        ("auth", "authentication_failed"),
        ("invalid-id", "invalid_input"),
        ("relative", "invalid_input"),
        ("missing-work", "workspace_unavailable"),
        ("nested", "workspace_unavailable"),
        ("outside", "workspace_unavailable"),
        ("link", "workspace_unavailable"),
        ("public-child", "workspace_unavailable"),
        ("public-root", "workspace_unavailable"),
    ],
)
def test_resume_diagnostics(kind, code, worker_cli, initial, fixture_env, monkeypatch):
    request = dict(initial)
    workspace = Path(initial["workspace"])
    if kind == "unknown":
        request["session_id"] = str(uuid4())
    elif kind == "invalid-id":
        request["session_id"] = "first"
    elif kind == "mismatch":
        monkeypatch.setenv("FIXTURE_MISMATCH", "1")
    elif kind == "missing-id":
        monkeypatch.setenv("FIXTURE_MISSING_SESSION", "1")
    elif kind == "auth":
        monkeypatch.setenv("FIXTURE_NATIVE_FAILURE", "Not logged in")
    elif kind == "relative":
        request["workspace"] = "workspaces/first"
    elif kind == "missing-work":
        request["workspace"] = str(workspace.parent / "missing")
    elif kind == "nested":
        nested = workspace / "nested"
        nested.mkdir(mode=0o700)
        request["workspace"] = str(nested)
    elif kind in ("outside", "link"):
        outside = fixture_env / "outside"
        outside.mkdir(mode=0o700)
        if kind == "link":
            link = workspace.parent / "link"
            link.symlink_to(outside)
            request["workspace"] = str(link)
        else:
            request["workspace"] = str(outside)
    elif kind == "public-child":
        workspace.chmod(0o755)
    elif kind == "public-root":
        workspace.parent.chmod(0o755)
    cli = cli_resume(worker_cli, request)
    result = json.loads(cli.stdout)
    assert result["error"]["code"] == code and result["error"]["remedy"]
    assert cli.returncode == (2 if code == "invalid_input" else 1)
    if code == "workspace_unavailable":
        assert (
            result["metadata"]["exit_code"] is None
            and "original" in result["error"]["message"]
        )
    if kind == "unknown":
        assert result["error"]["host"] == "cli"
        assert result["error"]["layer"] == "harness"
        assert result["error"]["field"] == "session_id"
    if kind in ("mismatch", "missing-id"):
        assert (
            result["session_id"] is None
            and result["response"] is None
            and result["error"]["raw_output"].endswith(FOLLOWUP)
        )
        assert (
            result["metadata"]["exit_code"] == 0
            and "Expected session" in result["error"]["detail"]
        )
    assert (workspace / "received.txt").read_text() == FIRST


@pytest.mark.asyncio
async def test_tasks_start_cli_resume_tasks_resume(
    fixture_env, fixture_entry, worker_cli, monkeypatch
):
    monkeypatch.setenv("FIXTURE_SESSION_CONTINUATION", "1")
    monkeypatch.setenv("FIXTURE_PERMISSION_DENIAL", "1")
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        first_handle = await mcp.start(backend="claude", task=FIRST, web=True)
        first = (await mcp.terminal(first_handle))["result"]["structuredContent"]
        cli = cli_resume(worker_cli, first)
        assert cli.returncode == 0 and b"tool_permission_denied" in cli.stderr
        second = json.loads(cli.stdout)
        bind = {key: second[key] for key in ("backend", "session_id", "workspace")}
        rejected = await mcp.request(
            "tools/call",
            {
                "name": "resume",
                "arguments": dict(bind, task=FOLLOWUP),
            },
            modern=False,
        )
        assert rejected["error"]["code"] == -32021
        assert rejected["error"]["data"]["requiredCapabilities"] == {
            "extensions": {TASKS: {}}
        }
        assert "dry-worker resume" in rejected["error"]["message"]
        last_handle = await mcp.call_task("resume", task=FOLLOWUP, **bind)
        assert first_handle["taskId"] != last_handle["taskId"]
        last = (await mcp.terminal(last_handle))["result"]["structuredContent"]
        for key in (
            "workspace",
            "session_id",
            "response",
            "warnings",
        ):
            assert second[key] == last[key]
        assert second["metadata"]["exit_code"] == last["metadata"]["exit_code"]
        assert (
            second["request"]["permissions"]["web"]
            == last["request"]["permissions"]["web"]
        )
        assert second["request"]["permissions"] == last["request"]["permissions"]
        assert last["response"]["answer"] == FIRST + "\n追問：" + FOLLOWUP
        assert (Path(last["workspace"]) / "received.txt").read_text() == FIRST
        unknown = dict(bind, session_id=str(uuid4()))
        failed_cli = cli_resume(worker_cli, unknown)
        assert failed_cli.returncode == 1
        failed_handle = await mcp.call_task("resume", task=FOLLOWUP, **unknown)
        failed = (await mcp.terminal(failed_handle))["result"]["structuredContent"]
        cli_failure = json.loads(failed_cli.stdout)
        assert failed["status"] == cli_failure["status"] == "failed"
        assert (
            failed["metadata"]["exit_code"] == cli_failure["metadata"]["exit_code"] == 1
        )
        assert failed["error"] == dict(cli_failure["error"], host="mcp")


@pytest.mark.asyncio
async def test_legacy_resume_refuses_before_launch_then_cli_runs_once(
    initial, fixture_env, fixture_entry, worker_cli, monkeypatch
):
    log = fixture_env / "resume-launches"
    monkeypatch.setenv("FIXTURE_RESUME_LAUNCH_LOG", str(log))
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        await mcp.request(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "legacy-resume", "version": "1"},
            },
            modern=None,
        )
        await mcp.send("notifications/initialized", {}, notification=True)
        bind = {key: initial[key] for key in ("backend", "session_id", "workspace")}
        refusal = await mcp.request(
            "tools/call",
            {
                "name": "resume",
                "arguments": dict(bind, task=FOLLOWUP),
            },
            modern=None,
        )
        assert refusal["error"]["code"] == -32021
        assert refusal["error"]["data"]["requiredCapabilities"] == {
            "extensions": {TASKS: {}}
        }
        assert "worker 尚未啟動" in refusal["error"]["message"]
        assert "dry-worker resume" in refusal["error"]["message"]
        assert not log.exists()
        cli = cli_resume(worker_cli, initial)
        assert cli.returncode == 0, cli.stderr
        assert json.loads(cli.stdout)["response"]["answer"].endswith(FOLLOWUP)
        assert log.read_text().splitlines() == ["resume"]


@pytest.mark.asyncio
@pytest.mark.parametrize("close_transport", [False, True], ids=["cancel", "eof"])
async def test_resume_process_group_is_reaped(
    initial,
    fixture_env,
    fixture_entry,
    monkeypatch,
    wait_for_child,
    assert_reaped,
    close_transport,
):
    monkeypatch.setenv("FIXTURE_CHILD", "1")
    bind = {key: initial[key] for key in ("backend", "session_id", "workspace")}
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        handle = await mcp.call_task("resume", task=FOLLOWUP, **bind)
        workspace = Path(initial["workspace"])
        pid = await wait_for_child(workspace / "child.pid")
        if not close_transport:
            ack = await mcp.request("tasks/cancel", {"taskId": handle["taskId"]})
            assert "error" not in ack
            assert (await mcp.terminal(handle))["status"] == "cancelled"
            async with asyncio.timeout(8):
                while True:
                    try:
                        os.kill(pid, 0)
                    except ProcessLookupError:
                        break
                    await asyncio.sleep(0.05)
    assert_reaped(pid)
    assert (workspace / "received.txt").read_text() == FIRST
