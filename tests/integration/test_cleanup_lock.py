"""Cleanup and dispatch locks across processes, with isolated profiles.

The cleaners are fakes. Nothing is deleted.
"""

import asyncio
import json
import os
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import pytest

from drydock_agents.adapters import BACKENDS
from drydock_agents.core import execution, profiles
from drydock_agents.core import runner as runner_module
from drydock_agents.core.cleanup import (
    Candidate,
    CleanupError,
    GroupResult,
    Outcome,
    Plan,
    Reason,
    parse_window,
    run_cleanup,
)
from drydock_agents.core.profile_lock import AccountProfiles
from drydock_agents.core.runner import Runner
from drydock_agents.core.schemas import StartRequest, Status, WorkspaceAccess
from drydock_agents.core.settings import Settings

pytestmark = pytest.mark.asyncio

ROOT = UUID(int=1)
# The sleeping child would keep the lock alive if its descriptor were inherited.
HOLDER = """
import asyncio, subprocess, sys
from pathlib import Path
from drydock_agents.core import profiles
from drydock_agents.core.profile_lock import AccountProfiles, shared

mode, home, backend = sys.argv[1:]
profiles.account_home = lambda: Path(home)

async def main():
    access = AccountProfiles()
    async with access.open(backend) as profile:
        key = profile.key
    lock = shared(profile.path) if mode == "shared" else access.exclusive(key)
    async with lock:
        child = subprocess.Popen(
            ["/bin/sleep", "60"],
            close_fds=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        print(child.pid, flush=True)
        sys.stdin.read()

asyncio.run(main())
"""


@contextmanager
def hold(mode, root, backend="claude"):
    """Hold a lock in another process until its stdin closes or it is killed."""
    process = subprocess.Popen(
        [sys.executable, "-c", HOLDER, mode, str(root.parent), backend],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert process.stdin is not None and process.stdout is not None
    child = None
    try:
        child = int(process.stdout.readline())
        yield process, child
    finally:
        process.stdin.close()
        try:
            process.wait(timeout=10)
        finally:
            process.kill()
            process.wait()
            process.stdout.close()
            if child is not None:
                os.kill(child, signal.SIGKILL)


class FakeCleaner:
    def __init__(self, executed):
        self.executed = executed

    async def scan(self, profile, window):
        group = Candidate(ROOT, frozenset({ROOT}), window.cutoff_ns - 1, None, None)
        return Plan(profile.key, window, (group,), ())

    async def execute(self, profile, plan):
        self.executed.append(profile.key.backend)
        yield GroupResult(ROOT, Outcome.DELETED)


class FakeUI:
    def __init__(self, on_confirm=None):
        self.on_confirm = on_confirm

    def show_preview(self, summary):
        pass

    def confirm(self):
        if self.on_confirm:
            self.on_confirm()
        return True

    def show_result(self, report):
        pass


async def clean(*backends, on_confirm=None):
    executed = []
    async with asyncio.timeout(15):
        report = await run_cleanup(
            parse_window("30d", time.time_ns()),
            backends,
            cleaners=dict.fromkeys(backends, lambda: FakeCleaner(executed)),
            profiles=AccountProfiles(),
            ui=FakeUI(on_confirm),
            dry_run=False,
        )
    reasons = {
        item.backend: [notice.reason for notice in item.notices]
        for item in report.backends
        if item.notices
    }
    return report, executed, reasons


async def is_busy(backend="claude"):
    access = AccountProfiles()
    async with access.open(backend) as profile:
        key = profile.key
    try:
        async with access.exclusive(key):
            return False
    except CleanupError as exc:
        assert exc.reason is Reason.PROFILE_BUSY
        return True


def request(**options):
    timeout_s = options.pop("timeout_s", 30)
    return StartRequest(task="fixture", backend="claude", **options).model_copy(
        update={"timeout_s": timeout_s}
    )


@pytest.fixture
def runner(fixture_env):
    return Runner(Settings.load(), BACKENDS, "fixture")


async def test_workers_share_a_profile_and_cleanup_skips_only_that_backend(
    account_profiles,
):
    with hold("shared", account_profiles):
        with hold("shared", account_profiles):
            report, executed, reasons = await clean("claude", "codex")
            assert reasons == {"claude": [Reason.PROFILE_BUSY]}
            assert executed == ["codex"]
            assert report.exit_code == 1
            assert report.backends[0].unprocessed_groups == 1
        assert await is_busy()
    report, executed, _ = await clean("claude", "codex")
    assert executed == ["claude", "codex"] and report.exit_code == 0


async def test_cleanups_exclude_each_other_until_the_holder_dies(account_profiles):
    with hold("exclusive", account_profiles) as (holder, sleeper):
        _, executed, reasons = await clean("claude")
        assert reasons == {"claude": [Reason.PROFILE_BUSY]} and not executed
        holder.kill()
        assert holder.wait(timeout=10) == -signal.SIGKILL
        os.kill(sleeper, 0)  # The live child did not inherit the lock.
        report, executed, _ = await clean("claude")
        assert executed == ["claude"] and report.exit_code == 0


async def test_resume_can_run_while_cleanup_waits_for_confirmation(
    worker_cli, monkeypatch
):
    monkeypatch.setenv("FIXTURE_SESSION_CONTINUATION", "1")

    def dispatch(operation, *args):
        output = worker_cli(
            operation, "--json", "--backend", "claude", *args, prompt=b"fixture"
        )
        assert output.returncode == 0, output.stdout
        return json.loads(output.stdout)

    first = dispatch("start")
    resumed = []

    def resume():
        binding = ("--session-id", first["session_id"])
        resumed.append(dispatch("resume", *binding, "--workspace", first["workspace"]))

    report, executed, _ = await clean("claude", on_confirm=resume)
    assert resumed[0]["session_id"] == first["session_id"]
    assert executed == ["claude"] and report.exit_code == 0


async def test_profile_replaced_after_confirmation_is_not_cleaned(account_profiles):
    def replace():
        (account_profiles / "claude").rename(account_profiles / "old")
        (account_profiles / "claude").mkdir(mode=0o700)

    report, executed, reasons = await clean("claude", on_confirm=replace)
    assert reasons == {"claude": [Reason.PROFILE_CHANGED]}
    assert not executed and report.exit_code == 1


@pytest.mark.parametrize("ending", ["release", "cancel", "timeout"])
async def test_dispatch_waits_for_cleanup_without_blocking(
    runner, account_profiles, ending
):
    launched = []
    version = runner_module.Discovery.version

    async def record_version(self, *args, **kwargs):
        launched.append("version")
        return await version(self, *args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(runner_module.Discovery, "version", record_version)
        with hold("exclusive", account_profiles):
            worker = asyncio.create_task(
                runner.run(request(timeout_s=1 if ending == "timeout" else 30))
            )
            # These sleeps only finish if the waiting worker yields to the loop.
            for _ in range(10):
                await asyncio.sleep(0.03)
            assert not worker.done() and not launched
            if ending == "cancel":
                worker.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await worker
            if ending == "timeout":
                assert (await worker).status == Status.TIMED_OUT
        if ending == "release":
            assert (await worker).status == Status.COMPLETED
            assert launched == ["version"]
        else:
            assert not launched
            assert not runner.settings.workspace_root.exists()
    assert not await is_busy()


async def test_dispatch_reports_a_profile_that_cannot_be_locked(
    runner, account_profiles, monkeypatch
):
    select_profile = runner_module.select_profile

    def select_then_lose(result, **options):
        select_profile(result, **options)
        (account_profiles / "claude").rmdir()

    monkeypatch.setattr(runner_module, "select_profile", select_then_lose)
    result = await runner.run(request())
    assert result.status == Status.FAILED
    assert result.error.code == "worker_profile_unavailable"
    assert result.version is None and result.workspace is None
    assert not (account_profiles / "claude").exists()


@pytest.mark.parametrize("browser", [False, True])
async def test_cancelled_dispatch_unlocks_after_native_cleanup(
    runner, tmp_path, monkeypatch, wait_for_child, assert_reaped, browser
):
    events = []
    reap = execution._reap_group
    close_round = runner_module.BrowserRound.__aexit__

    async def record_reap(process):
        code = await reap(process)
        events.append(("reaped", await is_busy()))
        return code

    async def record_close(self, *exc_info):
        suppressed = await close_round(self, *exc_info)
        events.append(("channel closed", await is_busy()))
        return suppressed

    monkeypatch.setattr(execution, "_reap_group", record_reap)
    monkeypatch.setattr(runner_module.BrowserRound, "__aexit__", record_close)
    monkeypatch.setattr(execution, "TERMINATION_GRACE", 0.1)
    monkeypatch.setenv("FIXTURE_CHILD", "1")
    options = {}
    if browser:
        worktree = tmp_path / "worktree"
        worktree.mkdir()
        options = {
            "browser": True,
            "workspace_access": WorkspaceAccess(
                worktree=str(worktree), test_argv=["/bin/echo", "ok"]
            ),
        }
    # Browser storage must not overlap the temporary directories.
    with TemporaryDirectory(prefix=".cleanup-lock-", dir=Path.cwd()) as directory:
        home = Path(directory).resolve()
        (home / ".drydock-agents").mkdir(mode=0o700)
        (home / ".drydock-agents/claude").mkdir(mode=0o700)
        monkeypatch.setattr(profiles, "account_home", lambda: home)
        worker = asyncio.create_task(runner.run(request(**options)))
        try:
            async with asyncio.timeout(10):
                while not (
                    stamps := list(runner.settings.workspace_root.glob("*/child.pid"))
                ):
                    assert not worker.done(), worker.result().error
                    await asyncio.sleep(0.02)
            pid = await wait_for_child(stamps[0])
            assert await is_busy()
            events.clear()  # Drop the version probe.
        finally:
            worker.cancel()
            with pytest.raises(asyncio.CancelledError):
                await worker
            await runner.shutdown()
        expected = {("reaped", True)} | (
            {("channel closed", True)} if browser else set()
        )
        assert set(events) == expected
        assert not await is_busy()
        assert_reaped(pid)
