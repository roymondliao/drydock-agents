"""End-to-end acceptance tests for TASK-005 across CLI, stdio MCP, SIGKILL, and large trees."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import pytest
from tasks_stdio import mcp_stdio

from drydock_agents.core.browser import retention
from drydock_agents.core.browser.retention import (
    RETENTION_PERIOD_SECONDS,
    SCAN_BATCH_SIZE,
    SCAN_INTERVAL_SECONDS,
    RetentionScanSession,
    ScanState,
    channel_dir_name,
    closing_fd,
    open_browser_root,
    open_existing_dir,
    open_private_dir,
    publish_round,
    read_last_error,
    read_round_state,
    read_scan_state,
    round_dir_name,
    write_scan_state,
)

pytestmark = pytest.mark.asyncio

FIXTURES = Path(__file__).parents[1] / "fixtures"
RETENTION_FIXTURES = FIXTURES / "retention"


def _entry_argv() -> list[str]:
    return [sys.executable, str(RETENTION_FIXTURES / "acceptance_cli.py")]


@pytest.fixture
def acceptance_env(tmp_path: Path):
    """Isolated temporary profile (disjoint from /tmp), two worktrees, and fake claude."""
    executables = tmp_path / "bin"
    executables.mkdir()
    (executables / "python3").symlink_to(sys.executable)
    claude = executables / "claude"
    shutil.copyfile(RETENTION_FIXTURES / "worker.py", claude)
    claude.chmod(0o700)
    settings = tmp_path / "settings.toml"
    settings.write_text(
        "max_workers = 1\n"
        '[backends.claude]\nmodel = "claude-sonnet-4-6"\neffort = "medium"\n',
        encoding="utf-8",
    )
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    repo_a.mkdir()
    repo_b.mkdir()
    workspaces = tmp_path / "workspaces"

    with TemporaryDirectory(prefix=".browser-t005-", dir=Path.cwd()) as host_dir:
        account_home = Path(host_dir).resolve() / "home"
        account_home.mkdir(mode=0o700)
        account = account_home / ".drydock-agents"
        account.mkdir(mode=0o700)
        (account / "claude").mkdir(mode=0o700)
        browser_root = account / "browser"
        browser_root.mkdir(mode=0o700)

        base_env = {
            **os.environ,
            "FIXTURE_ACCOUNT_HOME": str(account_home),
            "FIXTURE_BROWSER_ACCOUNT": str(account),
            "FIXTURE_BROWSER_MODULES": str(FIXTURES),
            "DRY_WORKER_CONFIG": str(settings),
            "DRY_WORKER_WORKSPACE_ROOT": str(workspaces),
            "DRY_WORKER_BACKENDS": "claude",
            "PATH": str(executables),
        }
        base_env.pop("DRY_WORKER_DEPTH", None)
        yield {
            "tmp": tmp_path,
            "account": account,
            "browser_root": browser_root,
            "repo_a": repo_a,
            "repo_b": repo_b,
            "env": base_env,
        }


def _seed_finished_round(
    browser_root: Path,
    *,
    finished_at: int,
    extra_files: dict[str, bytes] | None = None,
) -> tuple[str, Path]:
    rid = uuid4().hex
    with (
        closing_fd(open_browser_root(browser_root)) as root_fd,
        closing_fd(open_private_dir(root_fd, "results", create=True)) as results_fd,
        publish_round(results_fd, rid) as handle,
    ):
        handle.mark_finished(finished_at)
    r_dir = browser_root / "results" / round_dir_name(rid)
    for rel, data in (extra_files or {}).items():
        target = r_dir / rel
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        target.write_bytes(data)
    return rid, r_dir


def _read_scan_ts(browser_root: Path) -> int | None:
    try:
        with (
            closing_fd(open_browser_root(browser_root)) as root_fd,
            closing_fd(
                open_private_dir(root_fd, ".retention", create=False)
            ) as retention_fd,
        ):
            state = read_scan_state(retention_fd)
            return state.last_scan_finished_at if state is not None else None
    except FileNotFoundError:
        return None


def _read_outcomes(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _wait_file(path: Path, *, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return
        time.sleep(0.01)
    raise AssertionError(f"Timed out waiting for {path}")


def _run_cli_browser(
    env: dict[str, str],
    worktree: Path,
    test_argv: list[str],
    *,
    prompt: bytes = b"acceptance task",
) -> subprocess.CompletedProcess[bytes]:
    # These calls assert a completed scan decision. Hold the fixture worker
    # until this particular invocation has closed its real scan session.
    if log := env.get("ACCEPTANCE_OUTCOME_LOG"):
        marker = str(Path(log).with_name(f"closed-{uuid4().hex}"))
        env = dict(
            env, ACCEPTANCE_CLOSED=marker, ACCEPTANCE_WAIT_BEFORE_WORKER_DONE=marker
        )
    return subprocess.run(
        [
            *_entry_argv(),
            "start",
            "--backend",
            "claude",
            "--browser",
            "--json",
            "--worktree",
            str(worktree),
            "--test-argv-json",
            json.dumps(test_argv),
        ],
        env=env,
        input=prompt,
        capture_output=True,
        timeout=20,
        check=False,
    )


async def test_two_worktrees_concurrent_cli_and_stdio_mcp_only_one_scans_and_worker_quota_unaffected(
    acceptance_env: dict,
):
    browser_root: Path = acceptance_env["browser_root"]
    repo_a: Path = acceptance_env["repo_a"]
    repo_b: Path = acceptance_env["repo_b"]
    t_now = 1_800_000_000

    _, expired_dir = _seed_finished_round(
        browser_root,
        finished_at=t_now - RETENTION_PERIOD_SECONDS - 60,
        extra_files={"attempt-1/artifacts/old.txt": b"expired"},
    )
    _, fresh_dir = _seed_finished_round(
        browser_root,
        finished_at=t_now - RETENTION_PERIOD_SECONDS + 3600,
    )

    mcp_gate = acceptance_env["tmp"] / "mcp-gate"
    mcp_gate.mkdir()
    mcp_log = acceptance_env["tmp"] / "mcp-outcomes.jsonl"
    cli_log = acceptance_env["tmp"] / "cli-outcomes.jsonl"

    mcp_env = {
        **acceptance_env["env"],
        "ACCEPTANCE_NOW": str(t_now),
        "ACCEPTANCE_PAUSE_DIR": str(mcp_gate),
        "ACCEPTANCE_BATCH_SIZE": "1",
        "ACCEPTANCE_PAUSE_AT_BATCH": "2",
        "ACCEPTANCE_BUDGET_SECONDS": "60",
        "ACCEPTANCE_OUTCOME_LOG": str(mcp_log),
    }
    cli_env = {
        **acceptance_env["env"],
        "ACCEPTANCE_NOW": str(t_now),
        "ACCEPTANCE_OUTCOME_LOG": str(cli_log),
    }
    pass_argv = ["/bin/echo", "pass"]

    async with mcp_stdio(_entry_argv(), repo_a, env=mcp_env) as mcp:
        # 1. MCP browser start on repo_a returns WHILE its scan holds scan.lock at batch 2.
        handle = await mcp.start(
            task="repo-a browser",
            backend="claude",
            browser=True,
            workspace_access={"worktree": str(repo_a), "test_argv": pass_argv},
        )
        terminal = await mcp.terminal(handle)
        assert terminal["status"] == "completed"
        mcp_result = terminal["result"]["structuredContent"]
        assert mcp_result["status"] == "completed"
        assert mcp_result["browser_test"]["status"] == "passed"
        await asyncio.to_thread(_wait_file, mcp_gate / "scan-entered")

        # 2. Ordinary worker quota (max_workers=1) on the same live MCP server is unaffected.
        plain_handle = await mcp.start(task="repo-a plain worker", backend="claude")
        plain_terminal = await mcp.terminal(plain_handle)
        assert plain_terminal["status"] == "completed"
        assert plain_terminal["result"]["structuredContent"]["status"] == "completed"

        # 3. Independent CLI process on repo_b contends for scan.lock -> explicitly lock_busy!
        cli_proc = await asyncio.to_thread(_run_cli_browser, cli_env, repo_b, pass_argv)
        assert cli_proc.returncode == 0, cli_proc.stderr
        assert cli_proc.stderr == b""
        assert json.loads(cli_proc.stdout)["status"] == "completed"
        cli_outcomes = _read_outcomes(cli_log)
        assert [row["outcome"] for row in cli_outcomes] == ["lock_busy"]
        assert expired_dir.exists()
        assert _read_scan_ts(browser_root) is None

        # 4. Release MCP's paused scan: MCP finishes deleting expired_dir and commits scan.json!
        (mcp_gate / "scan-release").touch()
        deadline = time.monotonic() + 10
        while not _read_outcomes(mcp_log) and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        mcp_outcomes = _read_outcomes(mcp_log)
        assert [row["outcome"] for row in mcp_outcomes] == ["completed"]
        assert _read_scan_ts(browser_root) == t_now
        assert not expired_dir.exists()
        assert fresh_dir.exists()
        assert not any(
            "retention" in json.dumps(msg).lower() for msg in mcp.other_messages
        )


async def test_sigkill_runner_with_live_redirected_group_preserves_then_observes_and_expires_after_14d(
    acceptance_env: dict,
):
    browser_root: Path = acceptance_env["browser_root"]
    repo_a: Path = acceptance_env["repo_a"]
    info_path = acceptance_env["tmp"] / "live-group.json"
    stop_path = acceptance_env["tmp"] / "stop-group"
    live_script = RETENTION_FIXTURES / "live_group.py"
    outcomes_log = acceptance_env["tmp"] / "sigkill-outcomes.jsonl"

    # Seed an initial recent scan so the doomed runner itself doesn't trigger a scan.
    t0 = 1_800_000_000
    with (
        closing_fd(open_browser_root(browser_root)) as root_fd,
        closing_fd(
            open_private_dir(root_fd, ".retention", create=True)
        ) as retention_fd,
    ):
        write_scan_state(retention_fd, ScanState(last_scan_finished_at=t0))

    doomed_env = {**acceptance_env["env"], "ACCEPTANCE_NOW": str(t0 + 10)}
    doomed = subprocess.Popen(
        [
            *_entry_argv(),
            "start",
            "--backend",
            "claude",
            "--browser",
            "--json",
            "--worktree",
            str(repo_a),
            "--test-argv-json",
            json.dumps(
                [sys.executable, str(live_script), str(info_path), str(stop_path)]
            ),
        ],
        env=doomed_env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    pgid: int | None = None
    try:
        assert doomed.stdin is not None
        doomed.stdin.write(b"start live group")
        doomed.stdin.close()

        await asyncio.to_thread(_wait_file, info_path)
        info = json.loads(info_path.read_text())
        pgid = int(info["pgid"])
        live_log = Path(info["live_log"])
        await asyncio.to_thread(_wait_file, live_log)

        round_dir = Path(info["artifacts"]).parent.parent
        round_id = retention.parse_round_dir_name(round_dir.name)
        assert round_id is not None
        channel_dir = browser_root / channel_dir_name(round_id)
        assert channel_dir.is_dir()

        # Hard-kill the runner with SIGKILL while redirected test group keeps writing artifacts.
        doomed.kill()
        await asyncio.to_thread(doomed.wait, 10)
        assert doomed.returncode == -signal.SIGKILL

        size_after_kill = live_log.stat().st_size
        deadline = time.monotonic() + 5
        while (
            live_log.stat().st_size <= size_after_kill and time.monotonic() < deadline
        ):
            await asyncio.sleep(0.05)
        assert live_log.stat().st_size > size_after_kill

        pass_argv = ["/bin/echo", "ok"]

        def run_scan_at(ts: int) -> None:
            res = _run_cli_browser(
                {
                    **acceptance_env["env"],
                    "ACCEPTANCE_NOW": str(ts),
                    "ACCEPTANCE_OUTCOME_LOG": str(outcomes_log),
                },
                repo_a,
                pass_argv,
            )
            assert res.returncode == 0, res.stderr
            assert res.stderr == b""

        # 1. Scan at T1 (+7d) while redirected group is STILL alive -> preserve result & channel.
        t1 = t0 + SCAN_INTERVAL_SECONDS
        await asyncio.to_thread(run_scan_at, t1)
        assert _read_scan_ts(browser_root) == t1
        assert _read_outcomes(outcomes_log)[-1]["outcome"] == "completed"
        assert round_dir.exists()
        assert channel_dir.exists()
        with (
            closing_fd(open_browser_root(browser_root)) as root_fd,
            closing_fd(open_private_dir(root_fd, "results", create=False)) as res_fd,
            closing_fd(open_existing_dir(res_fd, round_dir.name)) as r_fd,
        ):
            assert read_round_state(
                r_fd, expected_round_id=round_id
            ) == retention.RoundState(
                round_id=round_id, finished_at=None, abandoned_observed_at=None
            )

        # 2. Stop the test group and confirm ESRCH.
        stop_path.touch()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                os.killpg(pgid, 0)
            except ProcessLookupError:
                break
            await asyncio.sleep(0.05)
        else:
            pytest.fail("test process group remained alive after stop request")
        pgid = None

        # 3. Scan at T2 (+14d): first observation cleans channel, writes abandoned_observed_at=T2.
        t2 = t1 + SCAN_INTERVAL_SECONDS
        await asyncio.to_thread(run_scan_at, t2)
        assert _read_scan_ts(browser_root) == t2
        assert _read_outcomes(outcomes_log)[-1]["outcome"] == "completed"
        assert not channel_dir.exists()
        assert round_dir.exists()
        with (
            closing_fd(open_browser_root(browser_root)) as root_fd,
            closing_fd(open_private_dir(root_fd, "results", create=False)) as res_fd,
            closing_fd(open_existing_dir(res_fd, round_dir.name)) as r_fd,
        ):
            assert read_round_state(
                r_fd, expected_round_id=round_id
            ) == retention.RoundState(
                round_id=round_id, finished_at=None, abandoned_observed_at=t2
            )

        # 4. Scan at T3 = T2 + 7d: keeps original abandoned_observed_at=T2 and preserves result.
        t3 = t2 + SCAN_INTERVAL_SECONDS
        await asyncio.to_thread(run_scan_at, t3)
        assert _read_scan_ts(browser_root) == t3
        assert _read_outcomes(outcomes_log)[-1]["outcome"] == "completed"
        assert round_dir.exists()
        with (
            closing_fd(open_browser_root(browser_root)) as root_fd,
            closing_fd(open_private_dir(root_fd, "results", create=False)) as res_fd,
            closing_fd(open_existing_dir(res_fd, round_dir.name)) as r_fd,
        ):
            assert read_round_state(
                r_fd, expected_round_id=round_id
            ) == retention.RoundState(
                round_id=round_id, finished_at=None, abandoned_observed_at=t2
            )

        # 5. Scan at T4 = T2 + 14d: abandoned result is finally deleted.
        t4 = t2 + RETENTION_PERIOD_SECONDS
        await asyncio.to_thread(run_scan_at, t4)
        assert _read_scan_ts(browser_root) == t4
        assert _read_outcomes(outcomes_log)[-1]["outcome"] == "completed"
        assert not round_dir.exists()
    finally:
        stop_path.touch()
        if doomed.poll() is None:
            doomed.kill()
            doomed.wait(timeout=5)
        if pgid is not None:
            try:
                os.killpg(pgid, signal.SIGKILL)
            except ProcessLookupError:
                pass


async def test_silence_across_not_due_deleted_and_failed_plus_mcp_shutdown_and_cli_cancel_retry(
    acceptance_env: dict,
):
    browser_root: Path = acceptance_env["browser_root"]
    repo_a: Path = acceptance_env["repo_a"]
    pass_argv = ["/bin/echo", "ok"]
    t_base = 1_800_000_000
    outcomes_log = acceptance_env["tmp"] / "silence-outcomes.jsonl"

    # 1. Compare CLI outputs across: deleted (completed), not_due, and delete_failed (completed w/ diagnostic).
    _, exp_cli = _seed_finished_round(
        browser_root, finished_at=t_base - RETENTION_PERIOD_SECONDS - 10
    )
    cli_deleted = await asyncio.to_thread(
        _run_cli_browser,
        {
            **acceptance_env["env"],
            "ACCEPTANCE_NOW": str(t_base),
            "ACCEPTANCE_OUTCOME_LOG": str(outcomes_log),
        },
        repo_a,
        pass_argv,
    )
    assert cli_deleted.returncode == 0 and cli_deleted.stderr == b""
    assert not exp_cli.exists()
    assert _read_outcomes(outcomes_log)[-1]["outcome"] == "completed"
    assert _read_scan_ts(browser_root) == t_base

    # Not due (+10s < 168h):
    cli_not_due = await asyncio.to_thread(
        _run_cli_browser,
        {
            **acceptance_env["env"],
            "ACCEPTANCE_NOW": str(t_base + 10),
            "ACCEPTANCE_OUTCOME_LOG": str(outcomes_log),
        },
        repo_a,
        pass_argv,
    )
    assert cli_not_due.returncode == 0 and cli_not_due.stderr == b""
    assert _read_outcomes(outcomes_log)[-1]["outcome"] == "not_due"
    assert _read_scan_ts(browser_root) == t_base

    # Delete failed (read-only subdirectory inside expired round):
    t_fail = t_base + SCAN_INTERVAL_SECONDS
    fail_id, fail_dir = _seed_finished_round(
        browser_root,
        finished_at=t_fail - RETENTION_PERIOD_SECONDS - 10,
        extra_files={"attempt-1/artifacts/ro/stuck.txt": b"x"},
    )
    ro_sub = fail_dir / "attempt-1" / "artifacts" / "ro"
    ro_sub.chmod(0o500)
    try:
        cli_failed = await asyncio.to_thread(
            _run_cli_browser,
            {
                **acceptance_env["env"],
                "ACCEPTANCE_NOW": str(t_fail),
                "ACCEPTANCE_OUTCOME_LOG": str(outcomes_log),
            },
            repo_a,
            pass_argv,
        )
        assert cli_failed.returncode == 0 and cli_failed.stderr == b""
        assert _read_outcomes(outcomes_log)[-1]["outcome"] == "completed"
        assert _read_scan_ts(browser_root) == t_fail
        with (
            closing_fd(open_browser_root(browser_root)) as root_fd,
            closing_fd(
                open_private_dir(root_fd, ".retention", create=False)
            ) as retention_fd,
        ):
            err = read_last_error(retention_fd)
        assert err is not None and err.errno is not None

        for proc in (cli_deleted, cli_not_due, cli_failed):
            body = json.loads(proc.stdout)
            assert body["status"] == "completed"
            assert body["response"]["answer"] == "acceptance ok"
            assert body["browser_test"]["status"] == "passed"
            assert body["warnings"] == []
            assert body.get("error") is None
    finally:
        moved_ro = (
            browser_root
            / ".retention"
            / "deleting"
            / fail_id
            / "attempt-1"
            / "artifacts"
            / "ro"
        )
        if moved_ro.exists():
            moved_ro.chmod(0o700)
        if ro_sub.exists():
            ro_sub.chmod(0o700)

    # 2. MCP shutdown & CLI SIGTERM while holding scan.lock with partial progress -> retry completes!
    t_prev = t_fail
    t_retry = t_prev + SCAN_INTERVAL_SECONDS
    _, retry_dir = _seed_finished_round(
        browser_root,
        finished_at=t_retry - RETENTION_PERIOD_SECONDS - 10,
        extra_files={f"attempt-1/artifacts/f{i}.txt": b"v" for i in range(10)},
    )

    # 2a. STDIO MCP shutdown at batch 2 (holding scan.lock with batch 1 progress already done).
    mcp_gate = acceptance_env["tmp"] / "mcp-shutdown-gate"
    mcp_gate.mkdir()
    mcp_log = acceptance_env["tmp"] / "mcp-shutdown-outcomes.jsonl"
    mcp_env = {
        **acceptance_env["env"],
        "ACCEPTANCE_NOW": str(t_retry),
        "ACCEPTANCE_PAUSE_DIR": str(mcp_gate),
        "ACCEPTANCE_BATCH_SIZE": "2",
        "ACCEPTANCE_PAUSE_AT_BATCH": "2",
        "ACCEPTANCE_BUDGET_SECONDS": "60",
        "ACCEPTANCE_OUTCOME_LOG": str(mcp_log),
    }
    async with mcp_stdio(_entry_argv(), repo_a, env=mcp_env) as mcp:
        handle = await mcp.start(
            task="mcp shutdown test",
            backend="claude",
            browser=True,
            workspace_access={"worktree": str(repo_a), "test_argv": pass_argv},
        )
        terminal = await mcp.terminal(handle)
        mcp_body = terminal["result"]["structuredContent"]
        assert mcp_body["status"] == "completed"
        assert mcp_body["response"]["answer"] == "acceptance ok"
        assert mcp_body["warnings"] == []
        await asyncio.to_thread(_wait_file, mcp_gate / "scan-entered")

        async def release_on_stop() -> None:
            await asyncio.to_thread(_wait_file, mcp_gate / "stop-observed")
            (mcp_gate / "scan-release").touch()

        releaser = asyncio.create_task(release_on_stop())
    await releaser
    mcp_rows = _read_outcomes(mcp_log)
    assert len(mcp_rows) == 1
    assert mcp_rows[0]["outcome"] == "stopped"
    assert mcp_rows[0]["batches_run"] == 2
    assert mcp_rows[0]["entries_processed"] >= 1
    assert _read_scan_ts(browser_root) == t_prev

    # 2b. CLI SIGTERM at batch 2 (holding scan.lock with batch 1 progress) -> deterministic SIGTERM barrier!
    cli_gate = acceptance_env["tmp"] / "cli-cancel-gate"
    cli_gate.mkdir()
    cli_cancel_log = acceptance_env["tmp"] / "cli-cancel-outcomes.jsonl"
    sigterm_marker = acceptance_env["tmp"] / "cli-sigterm-received"
    cli_cancel_proc = subprocess.Popen(
        [
            *_entry_argv(),
            "start",
            "--backend",
            "claude",
            "--browser",
            "--json",
            "--worktree",
            str(repo_a),
            "--test-argv-json",
            json.dumps(pass_argv),
        ],
        env={
            **acceptance_env["env"],
            "ACCEPTANCE_NOW": str(t_retry),
            "ACCEPTANCE_PAUSE_DIR": str(cli_gate),
            "ACCEPTANCE_BATCH_SIZE": "2",
            "ACCEPTANCE_PAUSE_AT_BATCH": "2",
            "ACCEPTANCE_BUDGET_SECONDS": "60",
            "ACCEPTANCE_OUTCOME_LOG": str(cli_cancel_log),
            "ACCEPTANCE_SIGTERM_MARKER": str(sigterm_marker),
        },
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        assert cli_cancel_proc.stdin is not None
        cli_cancel_proc.stdin.write(b"cli cancel retry")
        cli_cancel_proc.stdin.close()
        await asyncio.to_thread(_wait_file, cli_gate / "stop-observed")
        cli_cancel_proc.send_signal(signal.SIGTERM)
        await asyncio.to_thread(_wait_file, sigterm_marker)
        assert cli_cancel_proc.poll() is None
        (cli_gate / "scan-release").touch()
        out_c, err_c = await asyncio.to_thread(cli_cancel_proc.communicate, None, 15)
        assert cli_cancel_proc.returncode == 128 + signal.SIGTERM, err_c
        assert out_c == b"" and err_c == b""
    finally:
        (cli_gate / "scan-release").touch()
        if cli_cancel_proc.poll() is None:
            cli_cancel_proc.kill()
            cli_cancel_proc.wait(timeout=5)
    cancel_rows = _read_outcomes(cli_cancel_log)
    assert len(cancel_rows) == 1
    assert cancel_rows[0]["outcome"] == "stopped"
    assert cancel_rows[0]["batches_run"] == 2
    assert cancel_rows[0]["entries_processed"] >= 1
    assert _read_scan_ts(browser_root) == t_prev

    # 2c. Final unpaused CLI call retries, finishes deleting retry_dir & fail_id, and commits t_retry!
    final_cli = await asyncio.to_thread(
        _run_cli_browser,
        {
            **acceptance_env["env"],
            "ACCEPTANCE_NOW": str(t_retry),
            "ACCEPTANCE_OUTCOME_LOG": str(outcomes_log),
        },
        repo_a,
        pass_argv,
    )
    assert final_cli.returncode == 0 and final_cli.stderr == b""
    assert _read_outcomes(outcomes_log)[-1]["outcome"] == "completed"
    assert not retry_dir.exists()
    assert not (browser_root / ".retention" / "deleting" / fail_id).exists()
    assert _read_scan_ts(browser_root) == t_retry


async def test_large_small_files_batch_budget_cancellation_and_cli_shutdown_measurement(
    acceptance_env: dict,
):
    browser_root: Path = acceptance_env["browser_root"]
    repo_a: Path = acceptance_env["repo_a"]
    t_now = 1_800_000_000
    expired_ts = t_now - RETENTION_PERIOD_SECONDS - 10

    # Part 1: 500 small files across 10 nested subdirectories with default batch_size=32.
    many_files = {
        f"attempt-1/artifacts/dir-{d:02d}/file-{f:03d}.txt": b"x"
        for d in range(10)
        for f in range(50)
    }
    rid1, rdir1 = _seed_finished_round(
        browser_root, finished_at=expired_ts, extra_files=many_files
    )

    stop_early = threading.Event()
    with RetentionScanSession(
        browser_root,
        stop_event=stop_early,
        batch_size=SCAN_BATCH_SIZE,
        now_fn=lambda: t_now,
    ) as partial:
        assert partial.step_batch() is True
        assert partial.step_batch() is True
        assert partial.step_batch() is True
        stop_early.set()
        assert partial.step_batch() is False
        assert partial.outcome == "stopped"
        assert partial.entries_processed <= 3 * SCAN_BATCH_SIZE

    deleting_1 = browser_root / ".retention" / "deleting" / rid1
    assert not rdir1.exists()
    assert deleting_1.is_dir()
    assert _read_scan_ts(browser_root) is None

    with RetentionScanSession(
        browser_root, batch_size=SCAN_BATCH_SIZE, now_fn=lambda: t_now
    ) as resume_scan:
        while resume_scan.step_batch():
            pass
        assert resume_scan.outcome == "completed"
        assert resume_scan.batches_run > 10
    assert not deleting_1.exists()
    assert _read_scan_ts(browser_root) == t_now

    # Part 2: Real CLI teardown over 500 small files with a deterministic barrier ensuring
    # batch 2 is in flight before the worker finishes; report measured teardown time without a brittle SLA.
    t_cli = t_now + SCAN_INTERVAL_SECONDS
    rid2, _ = _seed_finished_round(
        browser_root,
        finished_at=t_cli - RETENTION_PERIOD_SECONDS - 10,
        extra_files=many_files,
    )
    large_gate = acceptance_env["tmp"] / "large-gate"
    large_gate.mkdir()
    worker_done = acceptance_env["tmp"] / "worker-done"
    cli_large_log = acceptance_env["tmp"] / "cli-large-outcomes.jsonl"
    pass_argv = ["/bin/echo", "ok"]

    cli_proc = subprocess.Popen(
        [
            *_entry_argv(),
            "start",
            "--backend",
            "claude",
            "--browser",
            "--json",
            "--worktree",
            str(repo_a),
            "--test-argv-json",
            json.dumps(pass_argv),
        ],
        env={
            **acceptance_env["env"],
            "ACCEPTANCE_NOW": str(t_cli),
            "ACCEPTANCE_PAUSE_DIR": str(large_gate),
            "ACCEPTANCE_PAUSE_AT_BATCH": "2",
            "ACCEPTANCE_WAIT_BEFORE_WORKER_DONE": str(large_gate / "scan-entered"),
            "ACCEPTANCE_WORKER_DONE": str(worker_done),
            "ACCEPTANCE_OUTCOME_LOG": str(cli_large_log),
        },
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        assert cli_proc.stdin is not None
        cli_proc.stdin.write(b"cli large tree measurement")
        cli_proc.stdin.close()
        await asyncio.to_thread(_wait_file, worker_done)
        t_worker_done = time.monotonic()
        await asyncio.to_thread(_wait_file, large_gate / "stop-observed")
        assert (browser_root / ".retention" / "deleting" / rid2).is_dir()
        (large_gate / "scan-release").touch()
        stdout, stderr = await asyncio.to_thread(cli_proc.communicate, None, 15)
        teardown_s = time.monotonic() - t_worker_done
    finally:
        if cli_proc.poll() is None:
            cli_proc.kill()
            cli_proc.wait(timeout=5)

    assert cli_proc.returncode == 0, stderr
    assert stderr == b""
    assert json.loads(stdout)["status"] == "completed"
    large_rows = _read_outcomes(cli_large_log)
    assert len(large_rows) == 1
    assert large_rows[0]["outcome"] == "stopped"
    assert large_rows[0]["batches_run"] == 2
    assert large_rows[0]["entries_processed"] >= 1
    print(
        f"CLI teardown over 500 small files: {teardown_s * 1000:.1f} ms "
        f"(outcome={large_rows[0]['outcome']}, batches={large_rows[0]['batches_run']}, "
        f"entries={large_rows[0]['entries_processed']})"
    )

    # Finish any remaining partial deletion cleanly on a follow-up scan.
    with RetentionScanSession(
        browser_root, batch_size=SCAN_BATCH_SIZE, now_fn=lambda: t_cli
    ) as cleanup_scan:
        while cleanup_scan.step_batch():
            pass
        assert cleanup_scan.outcome in ("completed", "not_due")
    assert not (browser_root / ".retention" / "deleting" / rid2).exists()
    assert not (browser_root / "results" / round_dir_name(rid2)).exists()
