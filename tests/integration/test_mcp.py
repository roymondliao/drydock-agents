import asyncio
import json
import os
import signal
from pathlib import Path

import pytest
from tasks_stdio import TASKS, mcp_stdio
from test_cli import PROMPT, RESPONSE


@pytest.mark.asyncio
async def test_required_tasks_handshake_handle_and_result(
    fixture_env, fixture_entry, monkeypatch
):
    monkeypatch.setenv("FIXTURE_DELAY", "0.5")
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        discovered = (await mcp.request("server/discover", {}))["result"]
        assert TASKS in discovered["capabilities"]["extensions"]
        listing = (await mcp.request("tools/list", {}))["result"]
        assert {tool["name"] for tool in listing["tools"]} == {
            "start",
            "resume",
            "list_backends",
            "get_worker_selection",
            "configure_workers",
            "report_issue",
            "add_issue_update",
        }
        call = {"name": "start", "arguments": {"task": PROMPT, "backend": "claude"}}
        refused = await mcp.request("tools/call", call, modern=False)
        assert refused["error"]["code"] == -32021
        assert TASKS in refused["error"]["message"]
        assert refused["error"]["data"]["requiredCapabilities"] == {
            "extensions": {TASKS: {}}
        }
        assert "worker 尚未啟動" in refused["error"]["message"]
        assert not (fixture_env / "workspaces").exists()

        handle = await mcp.start(task=PROMPT, backend="claude")
        assert handle["status"] == "working" and "result" not in handle
        terminal = await mcp.terminal(handle)
        assert terminal["taskId"] == handle["taskId"]
        assert terminal["status"] == "completed"
        result = terminal["result"]["structuredContent"]
        assert "task_id" not in result
        assert result["response"]["answer"] == RESPONSE
        assert result["metadata"]["exit_code"] == 0
        workspace = Path(result["workspace"])
        assert list(workspace.parent.rglob("*")) == [
            workspace,
            workspace / "received.txt",
        ]
    async with mcp_stdio(fixture_entry, fixture_env) as restarted:
        unknown = await restarted.request("tasks/get", {"taskId": handle["taskId"]})
        assert unknown["error"]["code"] == -32602


@pytest.mark.asyncio
async def test_tasks_workspace_access_schema_and_rejection(
    fixture_env, fixture_entry, worker_cli, monkeypatch
):
    launch_log = fixture_env / "launches.txt"
    monkeypatch.setenv("FIXTURE_LAUNCH_LOG", str(launch_log))
    glob_path = fixture_env / "checkout*"
    glob_path.mkdir()
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        listing = (await mcp.request("tools/list", {}))["result"]["tools"]
        for tool in listing:
            if tool["name"] in ("start", "resume"):
                access_schema = tool["inputSchema"]["properties"]["workspace_access"]
                (scope_schema,) = (
                    entry
                    for entry in access_schema["anyOf"]
                    if entry["type"] == "object"
                )
                assert scope_schema["required"] == ["worktree"]

        for access, code, field in (
            (
                {"worktree": str(fixture_env), "test_argv": "scalar"},
                "invalid_input",
                "workspace_access.test_argv",
            ),
            (
                {"worktree": str(glob_path)},
                "workspace_access_unsupported",
                "workspace_access.worktree",
            ),
        ):
            handle = await mcp.start(
                task=PROMPT, backend="claude", workspace_access=access
            )
            result = (await mcp.terminal(handle))["result"]["structuredContent"]
            assert result["error"]["code"] == code
            assert result["error"]["field"] == field
            args = ["--worktree", access["worktree"]]
            if "test_argv" in access:
                args += ["--test-argv-json", json.dumps(access["test_argv"])]
            cli = worker_cli(
                "start", "--backend", "claude", "--json", *args, prompt=PROMPT.encode()
            )
            assert cli.returncode in (1, 2)
            assert json.loads(cli.stdout)["error"] == result["error"]
    assert not launch_log.exists()


@pytest.mark.asyncio
async def test_agent_diagnostics_match_across_interfaces(
    fixture_env, fixture_entry, worker_cli, monkeypatch
):
    monkeypatch.setenv("FIXTURE_PERMISSION_DENIAL", "1")
    cli = worker_cli("start", "--backend", "claude", "--json", prompt=PROMPT.encode())
    assert cli.returncode == 0
    cli_result = json.loads(cli.stdout)
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        handle = await mcp.start(task=PROMPT, backend="claude")
        mcp_result = (await mcp.terminal(handle))["result"]["structuredContent"]
        assert (
            mcp_result["response"]["answer"]
            == cli_result["response"]["answer"]
            == RESPONSE
        )
        assert mcp_result["error"] is cli_result["error"] is None
        assert mcp_result["warnings"] == cli_result["warnings"]
        warning, fetch_command, other_command = cli_result["warnings"]
        assert (
            warning["severity"] == "warning"
            and warning["code"] == "tool_permission_denied"
        )
        assert "WebFetch" in warning["message"] and "authorize" in warning["remedy"]
        assert fetch_command["detail"].splitlines() == [
            "Requested command: mkdir -p /tmp/docs && cd /tmp/docs && curl -o page.md https://example.com/page.md",
            "The harness did not report which permission rule denied this call.",
            "Tool call ID: call-2",
        ]
        assert "Harness reason: Fixture policy denied Bash." in other_command["detail"]
        assert "fixture-private" not in cli.stdout.decode()
        assert warning["code"].encode() in cli.stderr

        handle = await mcp.start(task=PROMPT, backend="codex")
        error = (await mcp.terminal(handle))["result"]["structuredContent"]["error"]
        cli = worker_cli("start", "--backend", "codex", "--json")
        assert cli.returncode == 2 and json.loads(cli.stdout)["error"] == error
        assert error["severity"] == "error" and "backend=claude" in error["remedy"]


@pytest.mark.asyncio
async def test_legacy_host_is_refused_before_worker_launch(fixture_env, fixture_entry):
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        initialized = await mcp.request(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "legacy-test", "version": "1"},
            },
            modern=None,
        )
        assert TASKS not in initialized["result"]["capabilities"].get("extensions", {})
        await mcp.send("notifications/initialized", {}, notification=True)
        refusal = await mcp.request(
            "tools/call",
            {"name": "start", "arguments": {"task": PROMPT, "backend": "claude"}},
            modern=None,
        )
        assert refusal["error"]["code"] == -32021
        assert refusal["error"]["data"]["requiredCapabilities"] == {
            "extensions": {TASKS: {}}
        }
        assert "若本次目的是驗證 MCP 派工，請回報此結果" in refusal["error"]["message"]
        assert "若任務允許改用 CLI" in refusal["error"]["message"]
        assert "dry-worker start" in refusal["error"]["message"]
        assert not (fixture_env / "workspaces").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [True, False], ids=["tasks-cancel", "stdio-eof"])
async def test_tasks_cancel_and_eof_reap_worker_group(
    fixture_env,
    fixture_entry,
    monkeypatch,
    wait_for_child,
    assert_reaped,
    cancel,
):
    monkeypatch.setenv("FIXTURE_CHILD", "1")
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        handle = await mcp.start(task=PROMPT, backend="claude")
        async with asyncio.timeout(5):
            while not (paths := list((fixture_env / "workspaces").glob("*/child.pid"))):
                await asyncio.sleep(0.02)
        pid = await wait_for_child(paths[0])
        working = (await mcp.request("tasks/get", {"taskId": handle["taskId"]}))[
            "result"
        ]
        assert working["status"] == "working"
        assert working["statusMessage"] == "Backend: Claude Code"
        if cancel:
            ack = await mcp.request("tasks/cancel", {"taskId": handle["taskId"]})
            assert "error" not in ack
            assert (await mcp.terminal(handle))["status"] == "cancelled"
            async with asyncio.timeout(10):
                while True:
                    try:
                        os.kill(pid, 0)
                    except ProcessLookupError:
                        break
                    await asyncio.sleep(0.05)
    assert_reaped(pid)
    assert {path.name for path in paths[0].parent.iterdir()} == {
        "received.txt",
        "child.pid",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mode", "error"),
    [
        ("empty", "worker_failed"),
        ("truncated", "worker_output_invalid"),
        ("complete", "worker_failed"),
    ],
)
async def test_sigkill_exit_is_independent_of_native_stdout(
    fixture_env,
    fixture_entry,
    monkeypatch,
    mode,
    error,
):
    launch_log = fixture_env / "launches.txt"
    monkeypatch.setenv("FIXTURE_LAUNCH_LOG", str(launch_log))
    monkeypatch.setenv("FIXTURE_SIGKILL_OUTPUT", mode)
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        handle = await mcp.start(task=PROMPT, backend="claude")
        terminal = await mcp.terminal(handle)
        result = terminal["result"]["structuredContent"]
        assert result["status"] == "failed"
        assert (
            result["metadata"]["exit_code"] is None
            and result["metadata"]["exit_signal"] == signal.SIGKILL
        )
        assert result["error"]["code"] == error
        workspace = Path(result["workspace"])
        assert set(workspace.iterdir()) == {workspace / "received.txt"}
        assert result["response"] is None
        if mode == "empty":
            assert result["error"]["raw_output"] is None
            assert result["error"]["detail"] == "fixture stderr"
        elif mode == "truncated":
            assert result["error"]["raw_output"] == '{"type":"result","result":"片段'
        else:
            assert result["error"]["raw_output"] == "部分回答\n"
            assert result["session_id"] == "e231118b-c849-483f-a935-d1bd612b5333"
            assert result["error"]["detail"] == "fixture native failure"
        assert launch_log.read_text(encoding="utf-8") == "started\n"


@pytest.mark.asyncio
async def test_scoped_cli_and_mcp_use_same_argv_and_preserve_binding(
    fixture_env, fixture_entry, worker_cli, monkeypatch
):
    monkeypatch.setenv("FIXTURE_SESSION_CONTINUATION", "1")
    log = fixture_env / "worker-argv.jsonl"
    monkeypatch.setenv("FIXTURE_WORKER_ARGV", str(log))
    wire = fixture_env / "worker-request.jsonl"
    monkeypatch.setenv("FIXTURE_WORKER_REQUEST", str(wire))
    a, b, temporary, runtime = [
        fixture_env / name
        for name in ("checkout A", "checkout B", "test temp", "toolchain")
    ]
    for path in (a, b, temporary, runtime):
        path.mkdir()
    test_argv = ["/bin/sh", "test command.sh"]

    def cli(operation, worktree, *, binding=None):
        options = ()
        if binding:
            options = (
                "--session-id",
                binding["session_id"],
                "--workspace",
                binding["workspace"],
            )
        result = worker_cli(
            operation,
            "--backend",
            "claude",
            "--json",
            *options,
            "--worktree",
            str(worktree),
            "--temp-dir",
            str(temporary),
            "--runtime-dir",
            str(runtime),
            "--runtime-dir",
            str(runtime),
            "--test-argv-json",
            json.dumps(test_argv),
            prompt=PROMPT.encode(),
        )
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    def access(worktree):
        return {
            "worktree": str(worktree),
            "temp_dir": str(temporary),
            "runtime_dirs": [str(runtime), str(runtime)],
            "test_argv": test_argv,
        }

    def binding(result):
        return {key: result[key] for key in ("backend", "workspace", "session_id")}

    first = cli("start", a)
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:

        async def task(operation, worktree, **bind):
            handle = await mcp.call_task(
                operation,
                task=PROMPT,
                browser=False,
                workspace_access=access(worktree),
                **bind,
            )
            result = (await mcp.terminal(handle))["result"]["structuredContent"]
            assert result["status"] == "completed", result
            assert "browser_test" not in result
            return result

        second = await task("resume", b, **binding(first))
        third = await task("start", a, backend="claude")
    fourth = cli("resume", b, binding=binding(third))
    assert "browser_test" not in first and "browser_test" not in fourth
    assert binding(first) == binding(second)
    assert binding(third) == binding(fourth)
    assert first["workspace"] != third["workspace"]
    assert first["request"]["permissions"] == third["request"]["permissions"]
    assert second["request"]["permissions"] == fourth["request"]["permissions"]
    assert first["request"]["permissions"]["workspace_access"]["runtime_dirs"] == [
        str(runtime)
    ]
    assert [json.loads(line) for line in wire.read_text().splitlines()] == [
        {"task": PROMPT}
    ] * 4
    argv = [json.loads(line) for line in log.read_text().splitlines()]
    for observed, result in zip(argv, (first, second, third, fourth), strict=True):
        assert observed["cwd"] == result["workspace"]
        assert observed["tmpdir"] == str(temporary)
    assert argv[0]["argv"] == argv[2]["argv"]
    assert argv[1]["argv"] == argv[3]["argv"]
    assert f"Edit(/{b}/**)" in argv[1]["argv"]
    assert f"Edit(/{a}/**)" not in argv[1]["argv"]
