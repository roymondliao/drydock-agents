import json

import pytest
from tasks_stdio import mcp_stdio
from test_cli import PROMPT, RESPONSE

SESSION = "7bd743e7-c4a3-425c-9d0d-87cf5f6737a0"


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ("start", "resume"))
async def test_browser_round_contract_before_launch(
    fixture_env, fixture_entry, worker_cli, monkeypatch, operation
):
    core_requests = fixture_env / "core-requests.jsonl"
    launches = fixture_env / "launches"
    monkeypatch.setenv("FIXTURE_CORE_REQUEST_LOG", str(core_requests))
    monkeypatch.setenv("FIXTURE_LAUNCH_LOG", str(launches))
    project = fixture_env / "checkout with spaces"
    project.mkdir()
    argv = ["pnpm", "run", "test:e2e", "login and checkout", "", "*"]
    binding = {"session_id": SESSION, "workspace": str(fixture_env / "workspaces/past")}
    cli_args = ["--backend", "claude", "--browser"]
    if operation == "resume":
        cli_args += [
            "--session-id",
            binding["session_id"],
            "--workspace",
            binding["workspace"],
        ]
    cli_args += ["--worktree", str(project), "--test-argv-json", json.dumps(argv)]

    cli = worker_cli(operation, *cli_args, "--json", prompt=PROMPT.encode())
    assert cli.returncode == 1, cli.stderr
    local = json.loads(cli.stdout)
    assert b"Browser test:" not in cli.stderr
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        listing = (await mcp.request("tools/list", {}))["result"]["tools"]
        for tool in listing:
            if tool["name"] in ("start", "resume"):
                schema = tool["inputSchema"]
                assert schema["properties"]["browser"]["type"] == "boolean"
                assert schema["properties"]["browser"]["default"] is False
                assert "browser" not in schema["required"]
        handle = await mcp.call_task(
            operation,
            backend="claude",
            browser=True,
            workspace_access={"worktree": str(project), "test_argv": argv},
            task=PROMPT,
            **(binding if operation == "resume" else {}),
        )
        terminal = await mcp.terminal(handle)
        remote = terminal["result"]["structuredContent"]
        assert terminal["status"] == "completed"

    for result in (local, remote):
        assert result["status"] == "failed"
        assert result["error"]["code"] == "browser_runtime_unavailable"
        assert result["error"]["field"] == "browser"
        assert result["browser_test"] == {"status": "not_run", "attempts": []}
        assert result["exit_code"] is result["workspace"] is result["version"] is None
    assert local["error"] == remote["error"]
    local_request, remote_request = map(
        json.loads, core_requests.read_text().splitlines()
    )
    assert local_request == remote_request
    assert local_request["browser"] is True
    assert local_request["workspace_access"]["test_argv"] == argv
    assert not launches.exists()
    assert not (fixture_env / "workspaces").exists()


@pytest.mark.asyncio
async def test_invalid_browser_input_reports_same_field(
    fixture_env, fixture_entry, worker_cli, monkeypatch
):
    launches = fixture_env / "launches"
    requests = fixture_env / "requests"
    monkeypatch.setenv("FIXTURE_LAUNCH_LOG", str(launches))
    monkeypatch.setenv("FIXTURE_CORE_REQUEST_LOG", str(requests))
    worktree = str(fixture_env)
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        for access, field in (
            (None, "worktree"),
            ({"test_argv": ["pnpm"]}, "worktree"),
            ({"worktree": worktree}, "test_argv"),
            ({"worktree": worktree, "test_argv": None}, "test_argv"),
            ({"worktree": worktree, "test_argv": []}, "test_argv"),
            ({"worktree": worktree, "test_argv": "pnpm run test:e2e"}, "test_argv"),
            ({"worktree": worktree, "test_argv": ["pnpm", 7]}, "test_argv[1]"),
            ({"worktree": worktree, "test_argv": [" \t"]}, "test_argv"),
            ({"worktree": worktree, "test_argv": ["pnpm", "bad\0arg"]}, "test_argv[1]"),
        ):
            arguments = ["start", "--backend", "claude", "--browser", "--json"]
            for key, flag in (
                ("worktree", "--worktree"),
                ("test_argv", "--test-argv-json"),
            ):
                if access is not None and key in access:
                    arguments += [
                        flag,
                        worktree if key == "worktree" else json.dumps(access[key]),
                    ]
            cli = worker_cli(*arguments, prompt=PROMPT.encode())
            assert cli.returncode == 2, cli.stderr
            handle = await mcp.start(
                backend="claude", browser=True, workspace_access=access, task=PROMPT
            )
            result = (await mcp.terminal(handle))["result"]["structuredContent"]
            assert json.loads(cli.stdout) == result
            assert result["error"]["code"] == "invalid_input"
            assert result["error"]["field"] == f"workspace_access.{field}"

        handle = await mcp.start(backend="claude", browser="false", task=PROMPT)
        result = (await mcp.terminal(handle))["result"]["structuredContent"]
        assert result["error"]["code"] == "invalid_input"
        assert result["error"]["field"] == "browser"

    assert not requests.exists()
    assert not launches.exists()


def test_browser_text_summary_and_scoped_default(worker_cli, fixture_env):
    args = (
        "start",
        "--backend",
        "claude",
        "--worktree",
        str(fixture_env),
        "--test-argv-json",
        json.dumps(["pnpm", "run", "test:e2e"]),
    )
    browser = worker_cli(*args, "--browser", prompt=PROMPT.encode())
    assert browser.returncode == 1
    assert browser.stdout == b"failed\n"
    assert b"Browser test: not_run (0 attempts)" in browser.stderr
    assert b"browser_runtime_unavailable" in browser.stderr

    plain = worker_cli(*args, prompt=PROMPT.encode())
    assert plain.returncode == 0, plain.stderr
    assert plain.stdout == RESPONSE.encode()
    assert plain.stderr == b"Backend: Claude Code\n"
