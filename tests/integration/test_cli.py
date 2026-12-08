import asyncio
import json
import os
import signal
import stat
import subprocess
from pathlib import Path

import pytest
from rich.text import Text

PROMPT = "  社區迎新活動有哪些做法？\r\n\n保留空白與換行　🌏\n "
RESPONSE = f"第一段 🌱\n\n{PROMPT}\n第二段　再見。\n"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "backend, expected",
    [
        ("unknown-harness", "does not recognize"),
        ("codex", "cannot find"),
        ("agy", "cannot find"),
    ],
)
async def test_unsupported_backend_fails_with_stdin_still_open(
    fixture_entry, fixture_env, backend, expected
):
    cli = await asyncio.create_subprocess_exec(
        *fixture_entry,
        "start",
        "--backend",
        backend,
        "--json",
        "--progress",
        cwd=fixture_env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        assert await asyncio.wait_for(cli.wait(), 5) == 2
        assert cli.stdout is not None and cli.stderr is not None
        error = json.loads(await cli.stdout.read())["error"]
        assert error["code"] == "backend_unavailable"
        assert error["backend"] == backend
        assert "claude" in error["supported"]
        assert expected in error["message"]
        stderr = (await cli.stderr.read()).decode()
        assert expected in stderr
        assert "Backend:" not in stderr
        assert not (fixture_env / "workspaces").exists()
    finally:
        if cli.returncode is None:
            cli.kill()
            await cli.wait()


def test_cli_start_delivers_directly_without_records(worker_cli, fixture_env):
    start = worker_cli("start", "--backend", "claude", "--json", prompt=PROMPT.encode())
    assert start.returncode == 0, start.stderr
    assert not start.stderr
    started = json.loads(start.stdout)
    assert started["response"]["answer"] == RESPONSE
    assert started["session_id"] == "7bd743e7-c4a3-425c-9d0d-87cf5f6737a0"
    assert started["request"]["effort"] == "backend_default"
    assert started["request"]["timeout_s"] == 900
    assert started["request"]["model"] is None
    assert not started["request"]["permissions"]["web"]
    workspace = Path(started["workspace"])
    assert (workspace / "received.txt").read_bytes() == PROMPT.encode()
    assert not (workspace / ".git").exists()
    assert workspace.parent == fixture_env / "workspaces"
    assert list(workspace.parent.rglob("*")) == [workspace, workspace / "received.txt"]
    assert "diagnostics" not in started
    assert "browser_test" not in started
    assert started["metadata"]["config_dir"] == str(
        fixture_env / "account/.drydock-agents/claude"
    )
    assert stat.S_IMODE(workspace.stat().st_mode) == 0o700
    assert started["request"]["permissions"]["policy"] == "native"
    get = worker_cli("get", "obsolete", "--json")
    assert get.returncode == 2
    assert b"No such command" in get.stderr


@pytest.mark.parametrize("operation", ("start", "resume"))
def test_progress_help_exposes_only_opt_in_flag(worker_cli, operation):
    help_result = worker_cli(operation, "--help")
    assert help_result.returncode == 0
    help_text = Text.from_ansi(help_result.stdout.decode()).plain
    assert "--progress" in help_text
    assert "--no-progress" not in help_text


@pytest.mark.parametrize(
    "options",
    ((), ("--json", "--progress"), ("--json",)),
    ids=("text", "json-progress", "json"),
)
def test_closed_stderr_pipe_preserves_final_output(fixture_entry, fixture_env, options):
    reader, writer = os.pipe()
    os.close(reader)
    try:
        result = subprocess.run(
            [*fixture_entry, "start", "--backend", "claude", *options],
            cwd=fixture_env,
            input=PROMPT.encode(),
            stdout=subprocess.PIPE,
            stderr=writer,
            check=False,
            timeout=15,
        )
    finally:
        os.close(writer)
    assert result.returncode == 0
    if "--json" in options:
        payload = json.loads(result.stdout)
        assert payload["status"] == "completed"
        assert payload["response"]["answer"] == RESPONSE
    else:
        assert result.stdout == RESPONSE.encode()


def test_overrides_and_validation_before_acceptance(worker_cli, fixture_env):
    for args, code, prompt in (
        (("--timeout-s", "600"), "invalid_input", b"x"),
        (("--timeout-s", "1000"), "invalid_input", b"x"),
        ((), "invalid_input", b" \r\n"),
    ):
        invalid = worker_cli(
            "start", "--backend", "claude", "--json", "--progress", *args, prompt=prompt
        )
        assert invalid.returncode == 2, invalid.stderr
        assert json.loads(invalid.stdout)["error"]["code"] == code
        assert code.encode() in invalid.stderr
        assert b"Backend:" not in invalid.stderr
    assert not (fixture_env / "workspaces").exists()
    valid = worker_cli(
        "start",
        "--backend",
        "claude",
        "--web",
        "--model",
        "unlisted-native-model",
        "--effort",
        "unlisted-native-effort",
        "--timeout-s",
        "1200",
        "--json",
        prompt=b"x",
    )
    assert valid.returncode == 0, valid.stderr
    result = json.loads(valid.stdout)
    assert result["request"]["timeout_s"] == 1200
    assert result["request"]["permissions"]["web"] is True
    assert result["request"]["model"] == "unlisted-native-model"
    assert result["request"]["effort"] == "unlisted-native-effort"


def test_cli_parse_errors_include_a_next_step(worker_cli):
    run = worker_cli("start", "--backend", "claude", "--timeout-s", "later", "--json")
    assert run.returncode == 2
    issue = json.loads(run.stdout)["error"]
    assert issue["severity"] == "error" and "--timeout-s" in issue["message"]
    assert "start --help" in issue["remedy"]


def test_invalid_configuration_explains_how_to_fix_it(worker_cli, fixture_env):
    (fixture_env / "settings.toml").write_text("max_workers = 0")
    run = worker_cli("start", "--backend", "claude", "--json")
    assert run.returncode == 2
    issue = json.loads(run.stdout)["error"]
    assert issue["code"] == "configuration_invalid"
    assert issue["field"] == "max_workers" and "max_workers" in issue["message"]
    assert str(fixture_env / "settings.toml") in issue["remedy"]


def test_empty_config_and_recursion(worker_cli, fixture_env, monkeypatch):
    (fixture_env / "settings.toml").write_text("")
    started = worker_cli("start", "--backend", "claude", "--json", prompt=b"Launch")
    assert started.returncode == 0
    assert json.loads(started.stdout)["status"] == "completed"
    monkeypatch.setenv("DRY_WORKER_DEPTH", "1")
    nested = worker_cli("mcp")
    assert nested.returncode == 2
    assert nested.stdout == b""
    assert b"recursive_dispatch" in nested.stderr


def test_native_policy_failure_keeps_native_diagnostic(worker_cli, monkeypatch):
    message = "Sandbox is required but failed to initialize: Operation not permitted"
    monkeypatch.setenv("FIXTURE_NATIVE_FAILURE", message)
    started = worker_cli(
        "start", "--backend", "claude", "--json", prompt=PROMPT.encode()
    )
    assert started.returncode == 1
    failed = json.loads(started.stdout)
    assert failed["status"] == "failed"
    assert failed["error"]["code"] == "isolation_unavailable"
    assert failed["error"]["host"] == "cli"
    assert failed["error"]["layer"] == "bash_sandbox"
    assert failed["error"]["detail"] == message
    assert (Path(failed["workspace"]) / "received.txt").read_bytes() == PROMPT.encode()


def test_unknown_version_and_existing_profile_allow_dispatch(
    worker_cli, fixture_env, monkeypatch
):
    settings = fixture_env / "settings.toml"
    settings.write_text(
        'probe_url = "obsolete"\nweb_domains = []\n' + settings.read_text()
    )
    profile = str(fixture_env / "installed-claude-profile")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", profile)
    monkeypatch.setenv(
        "FIXTURE_EXPECT_NATIVE_PROFILE",
        str(fixture_env / "account/.drydock-agents/claude"),
    )
    monkeypatch.setenv("FIXTURE_UNKNOWN_VERSION", "1")
    started = worker_cli(
        "start", "--backend", "claude", "--json", prompt=PROMPT.encode()
    )
    assert started.returncode == 0, started.stderr
    result = json.loads(started.stdout)
    assert result["metadata"]["version"] is None
    assert result["status"] == "completed"
    assert result["response"]["answer"] == RESPONSE


def test_existing_workspace_location_and_files_are_preserved(
    worker_cli, fixture_env, monkeypatch
):
    monkeypatch.delenv("DRY_WORKER_WORKSPACE_ROOT")
    root = fixture_env / "legacy"
    monkeypatch.setenv("DRY_WORKER_STATE_DIR", str(root))
    (root / ".git").mkdir(parents=True)
    history = root / "tasks" / "old" / "result.json"
    history.parent.mkdir(parents=True)
    history.write_text("historical")
    workspaces = root / "workspaces"
    workspaces.mkdir(mode=0o700)
    existing = workspaces / "old-work"
    existing.mkdir()
    artifact = existing / "draft.txt"
    artifact.write_text("keep this")
    started = worker_cli("start", "--backend", "claude", "--json", prompt=b"x")
    assert started.returncode == 0, started.stderr
    result = json.loads(started.stdout)
    assert Path(result["workspace"]).parent == workspaces
    assert history.read_text() == "historical"
    assert artifact.read_text() == "keep this"
    assert list((root / "tasks").rglob("*.json")) == [history]


@pytest.mark.asyncio
async def test_background_cli_sigterm_reaps_worker(
    fixture_entry, fixture_env, monkeypatch, wait_for_child, assert_reaped
):
    monkeypatch.setenv("FIXTURE_CHILD", "1")
    cli = await asyncio.create_subprocess_exec(
        *fixture_entry,
        "start",
        "--backend",
        "claude",
        "--json",
        cwd=fixture_env,
        stdin=asyncio.subprocess.PIPE,
    )
    assert cli.stdin is not None
    cli.stdin.write(b"fixture")
    await cli.stdin.drain()
    cli.stdin.close()
    try:
        async with asyncio.timeout(5):
            while not (
                markers := list((fixture_env / "workspaces").glob("*/child.pid"))
            ):
                await asyncio.sleep(0.02)
        pid = await wait_for_child(markers[0])
        cli.terminate()
        assert await asyncio.wait_for(cli.wait(), 10) == 128 + signal.SIGTERM
        assert_reaped(pid)
    finally:
        if cli.returncode is None:
            cli.terminate()
            await asyncio.wait_for(cli.wait(), 10)
