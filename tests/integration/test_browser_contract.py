import asyncio
import json
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import pytest
from tasks_stdio import mcp_stdio
from test_browser_runtime import FIXTURE, IMAGE, docker_required
from test_cli import PROMPT, RESPONSE

SESSION = "7bd743e7-c4a3-425c-9d0d-87cf5f6737a0"
WHEEL_VENV = os.environ.get("DRY_WORKER_TEST_WHEEL_VENV")
HOST_PATH = os.environ.get("PATH", os.defpath)


@pytest.mark.asyncio
@docker_required
async def test_installed_browser_cli_and_mcp(
    browser_dispatch, fixture_env, monkeypatch
):
    if not WHEEL_VENV:
        pytest.skip("set DRY_WORKER_TEST_WHEEL_VENV to a clean wheel installation")
    venv = Path(WHEEL_VENV).resolve(strict=True)
    executable = str(venv / "bin/dry-worker")
    python = str(venv / "bin/python")
    repo = Path(__file__).parents[2]
    # Check the resource and module origin before installing subprocess fixture hooks.
    subprocess.run(
        [
            python,
            "-I",
            "-c",
            """
import importlib.resources
import subprocess
import sys
from pathlib import Path
from drydock_agents.core.browser import BrowserRound
from drydock_agents.interfaces.mcp_server import _WorkerTasks
import drydock_agents
import drydock_agents.core.browser.round as runtime
import drydock_agents.interfaces.mcp_server as server
for module in (drydock_agents, runtime, server):
    assert Path(module.__file__).is_relative_to(Path(sys.prefix)), module.__file__
assert BrowserRound.__module__ == runtime.__name__
assert _WorkerTasks.__module__ == server.__name__
resource = importlib.resources.files(runtime.__package__) / "request.sh"
assert resource.read_bytes() == Path(sys.argv[1]).read_bytes()
with importlib.resources.as_file(resource) as launcher:
    rejection = subprocess.run(["/bin/sh", str(launcher), "extra"], capture_output=True)
    assert rejection.returncode == 64 and b"takes no arguments" in rejection.stderr
""",
            str(repo / "src/drydock_agents/core/browser/request.sh"),
        ],
        cwd=fixture_env,
        check=True,
        timeout=15,
    )
    bootstrap = fixture_env / "bootstrap"
    bootstrap.mkdir()
    (bootstrap / "sitecustomize.py").write_text(
        """
import os
import sys
sys.path.insert(0, os.environ["FIXTURE_BROWSER_MODULES"])
from browser_dispatch import install
install()
"""
    )
    monkeypatch.setenv("PYTHONPATH", str(bootstrap))
    monkeypatch.setenv("PATH", os.pathsep.join((os.environ["PATH"], HOST_PATH)))
    monkeypatch.setenv("DRY_WORKER_BACKENDS", "claude")
    monkeypatch.setenv("FIXTURE_BROWSER_REAL_DOCKER", "1")
    monkeypatch.setenv("DRY_WORKER_BROWSER_IMAGE", IMAGE)
    monkeypatch.setenv("FIXTURE_BROWSER_ACTIONS", '["run","fix-html","run"]')

    a, b = (fixture_env / name for name in ("installed A", "installed B"))
    for project in (a, b):
        project.mkdir()
        subprocess.run(["git", "init", "--quiet", str(project)], check=True)
        for filename in ("index.html", "login.cjs"):
            shutil.copyfile(FIXTURE / filename, project / filename)
    (b / "run.sh").write_text(
        """set -eu
[ "$#" = 3 ] && [ "$1" = "spaced arg" ] && [ "$2" = "" ] && [ "$3" = "*" ] || exit 42
echo "INSTALLED_B_ARGV_OK"
exec node login.cjs
"""
    )
    argv_a = ["node", "login.cjs"]
    argv_b = ["/bin/sh", "run.sh", "spaced arg", "", "*"]

    def prepare(project):
        page = project / "index.html"
        page.write_text(page.read_text().replace("Login ready", "Login broken"))

    def cli(operation, project, argv, **binding):
        prepare(project)
        extra = [
            item
            for key, value in binding.items()
            for item in (f"--{key.replace('_', '-')}", value)
        ]
        result = subprocess.run(
            [
                executable,
                operation,
                "--backend",
                "claude",
                "--json",
                "--browser",
                "--worktree",
                str(project),
                "--test-argv-json",
                json.dumps(argv),
                *extra,
            ],
            cwd=fixture_env,
            input=b"Fix the login test.",
            capture_output=True,
            timeout=30,
        )
        assert result.returncode == 0, (result.stdout, result.stderr)
        return json.loads(result.stdout)

    def binding(result):
        return {key: result[key] for key in ("session_id", "workspace")}

    async with mcp_stdio([executable], fixture_env) as mcp:

        async def remote(operation, project, argv, **previous):
            prepare(project)
            handle = await mcp.call_task(
                operation,
                backend="claude",
                browser=True,
                task="Fix the login test.",
                workspace_access={"worktree": str(project), "test_argv": argv},
                **previous,
            )
            terminal = await mcp.terminal(handle, timeout=30)
            assert terminal["status"] == "completed"
            return terminal["result"]["structuredContent"]

        first = cli("start", a, argv_a)
        second = await remote("resume", b, argv_b, **binding(first))
        third = await remote("start", a, argv_a)
        fourth = cli("resume", b, argv_b, **binding(third))
        plain = await mcp.start(backend="claude", task="Ordinary installed dispatch.")
        plain_result = (await mcp.terminal(plain))["result"]["structuredContent"]
        assert (
            plain_result["status"] == "completed" and "browser_test" not in plain_result
        )

    assert binding(first) == binding(second)
    assert binding(third) == binding(fourth)
    for result, project in ((first, a), (second, b), (third, a), (fourth, b)):
        assert result["status"] == "completed" and result["exit_code"] == 0
        assert result["permissions"]["workspace_access"]["worktree"] == str(project)
        attempts = result["browser_test"]["attempts"]
        assert result["browser_test"]["status"] == "passed"
        assert [(attempt["number"], attempt["exit_code"]) for attempt in attempts] == [
            (1, 1),
            (2, 0),
        ]
        for attempt, label in zip(
            attempts, ("Login broken", "Login ready"), strict=True
        ):
            log = Path(attempt["log_path"]).read_text()
            assert f"LOGIN={label}" in log
            assert ("INSTALLED_B_ARGV_OK" in log) == (project == b)
            with ZipFile(attempt["artifacts"][0]) as trace:
                assert trace.testzip() is None
                assert any(path.endswith(".trace") for path in trace.namelist())

    launches = fixture_env / "rejected-launches"
    monkeypatch.setenv("FIXTURE_LAUNCH_LOG", str(launches))
    monkeypatch.setenv("FIXTURE_BROWSER_POLICY_FAIL", "1")
    rejected = subprocess.run(
        [
            executable,
            "start",
            "--backend",
            "claude",
            "--browser",
            "--json",
            "--worktree",
            str(a),
            "--test-argv-json",
            json.dumps(argv_a),
        ],
        cwd=fixture_env,
        input=b"Probe policy refusal.",
        capture_output=True,
        timeout=30,
    )
    assert rejected.returncode == 1, rejected.stderr
    async with mcp_stdio([executable], fixture_env) as mcp:
        handle = await mcp.start(
            backend="claude",
            browser=True,
            task="Probe policy refusal.",
            workspace_access={"worktree": str(a), "test_argv": argv_a},
        )
        terminal = await mcp.terminal(handle)
        assert terminal["status"] == "completed"
        refused_mcp = terminal["result"]["structuredContent"]
    refused_cli = json.loads(rejected.stdout)
    assert refused_cli["error"] == refused_mcp["error"]
    assert refused_cli["error"]["code"] == "browser_policy_unavailable"
    for result in (refused_cli, refused_mcp):
        assert result["status"] == "failed" and result["exit_code"] is None
        assert result["browser_test"] == {"status": "not_run", "attempts": []}
    assert not launches.exists()
    assert not list((browser_dispatch / "browser").glob("channel-*"))


@pytest.fixture
def browser_dispatch(fixture_env, monkeypatch):
    monkeypatch.setenv(
        "FIXTURE_BROWSER_MODULES", str(Path(__file__).parents[1] / "fixtures")
    )
    monkeypatch.setenv("DRY_WORKER_BROWSER_IMAGE", "fixture:local")
    with TemporaryDirectory(prefix=".browser-wire-", dir=Path.cwd()) as host:
        account = Path(host).resolve() / "account with spaces"
        account.mkdir(mode=0o700)
        (account / "claude").mkdir(mode=0o700)
        monkeypatch.setenv("FIXTURE_BROWSER_ACCOUNT", str(account))
        yield account


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ("start", "resume"))
async def test_browser_round_contract_before_launch(
    fixture_env, fixture_entry, worker_cli, monkeypatch, operation
):
    monkeypatch.delenv("DRY_WORKER_BROWSER_IMAGE", raising=False)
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
        workspace = Path(binding["workspace"])
        workspace.parent.mkdir(mode=0o700)
        workspace.mkdir(mode=0o700)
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
        assert result["exit_code"] is None
        assert Path(result["workspace"]).is_dir()
    assert local["error"] == remote["error"]
    local_request, remote_request = map(
        json.loads, core_requests.read_text().splitlines()
    )
    assert local_request == remote_request
    assert local_request["browser"] is True
    assert local_request["workspace_access"]["test_argv"] == argv
    assert not launches.exists()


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


def test_browser_text_summary_and_scoped_default(worker_cli, fixture_env, monkeypatch):
    monkeypatch.delenv("DRY_WORKER_BROWSER_IMAGE", raising=False)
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


@pytest.mark.asyncio
async def test_browser_cli_mcp_start_and_resume(
    browser_dispatch, fixture_entry, fixture_env, worker_cli, monkeypatch
):
    project = fixture_env / "checkout with spaces"
    project.mkdir()
    page = project / "page-state"
    page.write_text("broken")
    wire = fixture_env / "wire.jsonl"
    monkeypatch.setenv("FIXTURE_WORKER_REQUEST", str(wire))
    monkeypatch.setenv("FIXTURE_BROWSER_ACTIONS", '["run","fix","run"]')
    argv = ["node", "login test", "", "*"]

    def cli_round(operation, *extra):
        cli = worker_cli(
            operation,
            "--backend",
            "claude",
            "--browser",
            "--json",
            "--worktree",
            str(project),
            "--test-argv-json",
            json.dumps(argv),
            *extra,
            prompt=PROMPT.encode(),
        )
        assert cli.returncode == 0, cli.stderr
        assert cli.stderr == b""
        return json.loads(cli.stdout)

    async with mcp_stdio(fixture_entry, fixture_env) as mcp:

        async def mcp_round(operation, **binding):
            page.write_text("broken")
            handle = await mcp.call_task(
                operation,
                backend="claude",
                task=PROMPT,
                browser=True,
                workspace_access={"worktree": str(project), "test_argv": argv},
                **binding,
            )
            terminal = await mcp.terminal(handle)
            assert terminal["status"] == "completed"
            return terminal["result"]["structuredContent"]

        first = cli_round("start")
        second = await mcp_round(
            "resume",
            workspace=first["workspace"],
            session_id=first["session_id"],
        )
        third = await mcp_round("start")
        page.write_text("broken")
        fourth = cli_round(
            "resume",
            "--workspace",
            third["workspace"],
            "--session-id",
            third["session_id"],
        )

    for start, resumed in ((first, second), (third, fourth)):
        assert start["workspace"] == resumed["workspace"]
        assert start["session_id"] == resumed["session_id"] == SESSION

    for result in (first, second, third, fourth):
        assert result["status"] == "completed" and result["exit_code"] == 0
        assert result["structured_response"]["answer"]
        browser = result["browser_test"]
        assert browser["status"] == "passed"
        assert [
            (a["number"], a["status"], a["exit_code"]) for a in browser["attempts"]
        ] == [
            (1, "failed", 41),
            (2, "passed", 0),
        ]
        for attempt, state in zip(
            browser["attempts"], ("broken", "ready"), strict=True
        ):
            assert (
                Path(attempt["log_path"]).read_text() == f"{tuple(argv)!r}\n{state}\n"
            )
            with ZipFile(attempt["artifacts"][0]) as trace:
                assert trace.read("test.trace") == state.encode()
    requests = [json.loads(line) for line in wire.read_text().splitlines()]
    assert len(requests) == 4
    instructions = [item["task"] for item in requests]
    assert all(
        item.startswith(PROMPT) and '"test_argv"' not in item for item in instructions
    )
    assert len(set(instructions)) == 4
    assert not list((browser_dispatch / "browser").glob("channel-*"))


@pytest.mark.parametrize(
    ("mode", "state", "actions", "browser_status", "error"),
    (
        (
            "FIXTURE_BROWSER_PREPARE_FAIL",
            "ready",
            [],
            "not_run",
            "browser_runtime_unavailable",
        ),
        (
            "FIXTURE_BROWSER_POLICY_FAIL",
            "ready",
            [],
            "not_run",
            "browser_policy_unavailable",
        ),
        (None, "ready", [], "not_run", "browser_test_not_run"),
        (None, "broken", ["run"], "failed", "browser_test_failed"),
        (None, "error", ["run"], "error", "browser_test_error"),
        ("FIXTURE_NATIVE_FAILURE", "broken", ["run"], "failed", "worker_failed"),
        ("FIXTURE_NATIVE_FAILURE", "ready", ["run"], "passed", "worker_failed"),
        (
            "FIXTURE_NATIVE_FAILURE",
            "cleanup-error",
            ["run"],
            "error",
            "worker_failed",
        ),
        (
            "FIXTURE_CANDIDATE",
            "ready",
            ["run"],
            "passed",
            "response_schema_invalid",
        ),
    ),
)
def test_browser_dispatch_outcomes(
    browser_dispatch,
    fixture_env,
    worker_cli,
    monkeypatch,
    mode,
    state,
    actions,
    browser_status,
    error,
):
    launches = fixture_env / "launches"
    monkeypatch.setenv("FIXTURE_LAUNCH_LOG", str(launches))
    if mode:
        monkeypatch.setenv(
            mode,
            '{"answer":"missing artifacts"}'
            if mode == "FIXTURE_CANDIDATE"
            else "fixture failure",
        )
    monkeypatch.setenv("FIXTURE_BROWSER_ACTIONS", json.dumps(actions))
    project = fixture_env / "checkout"
    project.mkdir()
    (project / "page-state").write_text(state)
    cli = worker_cli(
        "start",
        "--backend",
        "claude",
        "--browser",
        "--json",
        "--worktree",
        str(project),
        "--test-argv-json",
        '["node"]',
        prompt=PROMPT.encode(),
    )
    assert cli.returncode == 1, cli.stderr
    result = json.loads(cli.stdout)
    assert result["status"] == "failed" and result["structured_response"] is None
    assert result["error"]["code"] == error
    browser = result["browser_test"]
    assert browser["status"] == browser_status
    if actions:
        (attempt,) = browser["attempts"]
        assert state in Path(attempt["log_path"]).read_text()
        assert attempt["exit_code"] == {"ready": 0, "broken": 41}.get(state)
    else:
        assert browser["attempts"] == []
    if error.endswith("_unavailable"):
        assert not launches.exists()
    else:
        assert launches.read_text() == "started\n"
    if state == "cleanup-error":
        (warning,) = result["warnings"]
        assert warning["code"] == "browser_cleanup_failed"
        assert warning["severity"] == "warning"
    assert not list((browser_dispatch / "browser").glob("channel-*"))


@pytest.mark.asyncio
async def test_mcp_browser_cancel_preserves_completed_trace(
    browser_dispatch, fixture_entry, fixture_env, monkeypatch
):
    project = fixture_env / "checkout"
    project.mkdir()
    (project / "page-state").write_text("ready")
    monkeypatch.setenv("FIXTURE_BROWSER_ACTIONS", '["run","block","run"]')
    browser = browser_dispatch / "browser"
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        handle = await mcp.start(
            backend="claude",
            task=PROMPT,
            browser=True,
            workspace_access={"worktree": str(project), "test_argv": ["node"]},
        )
        async with asyncio.timeout(10):
            while not any(
                "attempt active" in path.read_text()
                for path in browser.glob("results/*/attempt-2/output.log")
            ):
                await asyncio.sleep(0.02)
        ack = await mcp.request("tasks/cancel", {"taskId": handle["taskId"]})
        assert "error" not in ack
        assert (await mcp.terminal(handle))["status"] == "cancelled"
        async with asyncio.timeout(10):
            while list(browser.glob("channel-*")) or list(browser.glob("staging-*")):
                await asyncio.sleep(0.02)
        (trace_path,) = browser.glob("results/*/attempt-1/artifacts/trace.zip")
        with ZipFile(trace_path) as trace:
            assert trace.read("test.trace") == b"ready"
