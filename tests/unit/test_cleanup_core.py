"""Cleanup coordination with fake profiles, cleaners and UI. Nothing is deleted."""

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import cast
from uuid import UUID

import pytest

from drydock_agents.core import cleanup, profiles
from drydock_agents.core.cleanup import (
    NS_PER_DAY,
    NS_PER_SECOND,
    Candidate,
    CleanupError,
    GroupResult,
    Notice,
    Outcome,
    Plan,
    ProfileHandle,
    ProfileKey,
    Reason,
    SizeTotal,
    Status,
    interval_end_ns,
    parse_window,
    run_cleanup,
    select_backends,
)
from drydock_agents.core.errors import WorkerError

SUPPORTED = ("claude", "codex", "agy")
STARTED = 1_797_500_000 * NS_PER_SECOND + 123
WINDOW = parse_window("30d", STARTED)
SECRET = "SECRET prompt /private/path"
A, B, C, D = (UUID(int=number) for number in range(1, 5))


def deleted(root, **fields):
    return GroupResult(root, Outcome.DELETED, **fields)


class FakeProfiles:
    def __init__(self, events):
        self.events = events
        self.open_errors = {}
        self.lock_errors = {}
        self.replaced = set()
        self.held = None

    def key(self, backend):
        return ProfileKey(backend, 1, SUPPORTED.index(backend) + 10)

    @asynccontextmanager
    async def open(self, backend):
        self.events.append(("open", backend))
        if error := self.open_errors.get(backend):
            raise error
        try:
            yield ProfileHandle(Path(SECRET), 3, self.key(backend))
        finally:
            self.events.append(("close", backend))

    @asynccontextmanager
    async def exclusive(self, key):
        self.events.append(("lock", key.backend))
        if error := self.lock_errors.get(key.backend):
            raise error
        assert self.held is None
        self.held = key.backend
        if key.backend in self.replaced:
            key = ProfileKey(key.backend, key.device, key.inode + 100)
        try:
            yield ProfileHandle(Path(SECRET), 4, key)
        finally:
            self.held = None
            self.events.append(("unlock", key.backend))


class FakeCleaner:
    """Yield scripted results. Exceptions in the script are raised in place."""

    def __init__(self, env, backend, roots=(), *, script=None, sizes=None, notices=()):
        self.env = env
        self.backend = backend
        self.roots = roots
        self.script = [deleted(root) for root in roots] if script is None else script
        self.sizes = sizes or {}
        self.notices = notices
        self.scan_error = None
        self.make_plan = None
        self.windows = []
        self.plan = None
        self.executed = []

    async def scan(self, profile, window):
        self.windows.append(window)
        if self.scan_error:
            raise self.scan_error
        groups = tuple(
            Candidate(
                root,
                frozenset({root}),
                window.cutoff_ns - 1,
                self.sizes.get(root),
                SECRET,
            )
            for root in self.roots
        )
        self.plan = Plan(profile.key, window, groups, tuple(self.notices))
        if self.make_plan:
            self.plan = self.make_plan(self.plan)
        return self.plan

    async def execute(self, profile, plan):
        self.executed.append(plan)
        try:
            for step in self.script:
                if callable(step):
                    step = await step()
                if isinstance(step, BaseException):
                    raise step
                self.env.events.append(("result", self.backend))
                yield step
        finally:
            # The generator must be closed while the profile is still locked.
            assert self.env.profiles.held == self.backend
            self.env.events.append(("stopped", self.backend))


class FakeUI:
    def __init__(self, events):
        self.events = events
        self.answer = True
        self.previews = []

    def show_preview(self, summary):
        self.events.append(("preview", None))
        self.previews.append(summary)

    def confirm(self):
        self.events.append(("confirm", None))
        if callable(self.answer):
            return self.answer()
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer

    def show_result(self, report):
        raise AssertionError("The caller displays the final report")


class Env:
    def __init__(self):
        self.events = []
        self.profiles = FakeProfiles(self.events)
        self.ui = FakeUI(self.events)
        self.cleaners = {}
        self.factories = {}

    def add(self, backend, *args, **kwargs):
        cleaner = FakeCleaner(self, backend, *args, **kwargs)
        self.cleaners[backend] = cleaner
        self.factories[backend] = lambda: cleaner
        return cleaner

    async def run(self, *, dry_run=False, selected=None):
        report = await run_cleanup(
            WINDOW,
            selected or tuple(self.factories),
            cleaners=self.factories,
            profiles=self.profiles,
            ui=self.ui,
            dry_run=dry_run,
        )
        assert self.profiles.held is None
        assert SECRET not in repr((report, self.ui.previews))
        for item in report.backends:
            for notice in (*item.preview.notices, *item.notices):
                assert SECRET not in notice.message
        return report

    def count(self, event):
        return sum(name == event for name, _ in self.events)


@pytest.fixture
def env():
    return Env()


def reasons(notices):
    return [notice.reason for notice in notices]


def test_window_uses_exact_days_and_a_strict_cutoff():
    window = parse_window("7d", STARTED)
    assert (window.days, window.started_ns) == (7, STARTED)
    assert window.cutoff_ns == STARTED - 7 * 24 * 60 * 60 * 10**9
    assert window.expired(window.cutoff_ns - 1)
    assert not window.expired(window.cutoff_ns)
    assert not window.expired(window.cutoff_ns + 1)


@pytest.mark.parametrize("precision", [1, 60])
def test_truncated_times_use_the_end_of_their_interval(precision):
    stamp = 1_700_000_040  # on a minute boundary
    end = interval_end_ns(stamp, precision)
    assert end == (stamp + precision) * NS_PER_SECOND - 1
    boundary = (stamp + precision) * NS_PER_SECOND
    # The whole interval must be older than the cutoff.
    assert parse_window("1d", boundary + NS_PER_DAY).expired(end)
    assert not parse_window("1d", boundary + NS_PER_DAY - 1).expired(end)


@pytest.mark.parametrize(
    "raw",
    [
        "", " ", "d", "0d", "00d", "07d", "-1d", "+1d", "1.5d", "7", "24h", "7D",
        "7 d", " 7d", "7d ", "7d\n", "1_0d", "７d", "٧d", "7dd",
        "999999999d", "9" * 10 + "d", "9" * 10_000 + "d",
    ],
)  # fmt: skip
def test_invalid_window_is_a_usage_error_without_profile_access(raw, monkeypatch):
    def unexpected():
        raise AssertionError("No profile access before the arguments are valid")

    monkeypatch.setattr(profiles, "account_home", unexpected)
    with pytest.raises(WorkerError) as caught:
        parse_window(raw, STARTED)
    assert caught.value.error.code == "invalid_cli_usage"
    assert caught.value.error.field == "--older-than"
    assert "for example --older-than" in caught.value.error.message


def test_window_stops_at_the_earliest_utc_date():
    days = (STARTED - cleanup._EARLIEST_NS) // NS_PER_DAY
    assert parse_window(f"{days}d", STARTED).cutoff_ns >= cleanup._EARLIEST_NS
    with pytest.raises(WorkerError):
        parse_window(f"{days + 1}d", STARTED)


def test_explicit_backend_ignores_the_enabled_list(account_profiles, monkeypatch):
    (account_profiles / "config.toml").write_text('enabled_backends = ["codex"]\n')
    monkeypatch.setenv("DRY_WORKER_BACKENDS", "codex")
    assert select_backends("agy", SUPPORTED) == ("agy",)


def test_default_selection_follows_disk_then_environment(account_profiles, monkeypatch):
    monkeypatch.delenv("DRY_WORKER_BACKENDS", raising=False)
    (account_profiles / "config.toml").write_text(
        'enabled_backends = ["codex", "claude"]\n'
    )
    assert select_backends(None, SUPPORTED) == ("codex", "claude")
    monkeypatch.setenv("DRY_WORKER_BACKENDS", "agy,codex,agy")
    assert select_backends(None, SUPPORTED) == ("agy", "codex")


@pytest.mark.parametrize(
    ("config", "override"),
    [(None, None), ("enabled_backends = []\n", None), (None, "")],
)
def test_no_enabled_backend_asks_for_one(
    account_profiles, monkeypatch, config, override
):
    monkeypatch.delenv("DRY_WORKER_BACKENDS", raising=False)
    if config is not None:
        (account_profiles / "config.toml").write_text(config)
    if override is not None:
        monkeypatch.setenv("DRY_WORKER_BACKENDS", override)
    with pytest.raises(WorkerError) as caught:
        select_backends(None, SUPPORTED)
    assert "--backend" in caught.value.error.message


@pytest.mark.parametrize("requested", ["other", "", "Claude"])
def test_unknown_requested_backend_is_rejected(requested):
    with pytest.raises(WorkerError) as caught:
        select_backends(requested, SUPPORTED)
    assert caught.value.error.field == "--backend"


def test_unknown_configured_backend_is_rejected(account_profiles, monkeypatch):
    monkeypatch.setenv("DRY_WORKER_BACKENDS", "claude,other")
    with pytest.raises(WorkerError) as caught:
        select_backends(None, SUPPORTED)
    assert caught.value.error.code == "backend_selection_invalid"


@pytest.mark.asyncio
async def test_preview_scans_in_order_and_never_locks(env):
    env.add("codex", [A, B], sizes={A: 100})
    env.add("claude", [C])
    env.add("agy", notices=[Notice("agy", Reason.RECENT, 2, incomplete=False)])
    report = await env.run(dry_run=True)
    assert env.events == [
        ("open", "codex"),
        ("close", "codex"),
        ("open", "claude"),
        ("close", "claude"),
        ("open", "agy"),
        ("close", "agy"),
        ("preview", None),
    ]
    assert all(cleaner.windows == [WINDOW] for cleaner in env.cleaners.values())
    (summary,) = env.ui.previews
    assert (summary.window, summary.dry_run, summary.groups) == (WINDOW, True, 3)
    assert [item.estimated for item in summary.backends] == [
        SizeTotal(known_bytes=100, unknown_groups=1),
        SizeTotal(known_bytes=None, unknown_groups=1),
        SizeTotal(known_bytes=0, unknown_groups=0),
    ]
    assert (report.status, report.exit_code) == (Status.PREVIEWED, 0)


@pytest.mark.asyncio
async def test_no_candidates_does_not_ask(env):
    env.add("claude")
    report = await env.run()
    assert (report.status, report.exit_code) == (Status.EMPTY, 0)
    assert env.count("confirm") == env.count("lock") == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "status", "code"),
    [
        (False, Status.DECLINED, 0),
        (None, Status.DECLINED, 0),
        ("yes", Status.DECLINED, 0),
        (EOFError(), Status.UNCONFIRMED, 1),
        (KeyboardInterrupt(), Status.INTERRUPTED, 130),
    ],
)
async def test_nothing_runs_without_confirmation(env, answer, status, code):
    cleaner = env.add("claude", [A])
    env.ui.answer = answer
    report = await env.run()
    assert (report.status, report.exit_code) == (status, code)
    assert report.backends[0].unprocessed_groups == 1
    assert env.count("lock") == 0
    assert cleaner.executed == []


@pytest.mark.asyncio
async def test_declining_keeps_the_scan_failure(env):
    env.add("claude", [A])
    env.add("codex").scan_error = RuntimeError(SECRET)
    env.ui.answer = False
    report = await env.run()
    assert (report.status, report.exit_code) == (Status.DECLINED, 1)


@pytest.mark.asyncio
async def test_one_confirmation_runs_the_original_plans(env):
    script = [deleted(A, removed_items=3, reported_bytes=70), deleted(B)]
    claude = env.add("claude", [A, B], script=script)
    empty = env.add("codex")
    agy = env.add("agy", [C])
    report = await env.run()
    assert env.count("confirm") == 1
    assert len(claude.executed) == len(agy.executed) == 1
    assert claude.executed[0] is claude.plan
    assert agy.executed[0] is agy.plan
    assert empty.executed == []
    assert env.events[env.events.index(("confirm", None)) + 1 :] == [
        ("lock", "claude"),
        ("result", "claude"),
        ("result", "claude"),
        ("stopped", "claude"),
        ("unlock", "claude"),
        ("lock", "agy"),
        ("result", "agy"),
        ("stopped", "agy"),
        ("unlock", "agy"),
    ]
    first = report.backends[0]
    assert first.count(Outcome.DELETED) == 2
    assert first.released == SizeTotal(known_bytes=70, unknown_groups=1)
    assert (report.status, report.exit_code) == (Status.EXECUTED, 0)


@pytest.mark.asyncio
async def test_out_of_plan_result_stops_the_backend(env):
    env.add("claude", [A, B], script=[deleted(A), deleted(D), deleted(B)])
    env.add("codex", [C])
    report = await env.run()
    claude, codex = report.backends
    assert [result.root for result in claude.results] == [A]
    assert claude.unprocessed_groups == 1
    assert reasons(claude.notices) == [Reason.RESULT_MISMATCH]
    assert codex.count(Outcome.DELETED) == 1
    assert report.exit_code == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("second", "outcome"),
    [
        (deleted(A, reported_bytes=5), Outcome.DELETED),
        (
            GroupResult(A, Outcome.FAILED, Reason.DELETE_FAILED),
            Outcome.UNKNOWN,
        ),
    ],
)
async def test_duplicate_result_is_not_another_success(env, second, outcome):
    script = [deleted(A, reported_bytes=5), second, deleted(B)]
    env.add("claude", [A, B], script=script)
    report = await env.run()
    (claude,) = report.backends
    assert [result.outcome for result in claude.results] == [outcome]
    assert claude.unprocessed_groups == 1
    assert reasons(claude.notices) == [Reason.RESULT_DUPLICATE]
    assert report.exit_code == 1


@pytest.mark.asyncio
async def test_unknown_result_stops_only_that_backend(env):
    unknown = GroupResult(B, Outcome.UNKNOWN, Reason.RESULT_UNKNOWN)
    env.add("claude", [A, B, C], script=[deleted(A), unknown, deleted(C)])
    env.add("codex", [D])
    report = await env.run()
    claude, codex = report.backends
    assert claude.count(Outcome.DELETED) == claude.count(Outcome.UNKNOWN) == 1
    assert claude.unprocessed_groups == 1
    assert claude.released == SizeTotal(known_bytes=None, unknown_groups=2)
    assert codex.count(Outcome.DELETED) == 1
    assert report.exit_code == 1


@pytest.mark.asyncio
async def test_skips_and_partial_failures_keep_their_progress(env):
    script = [
        GroupResult(A, Outcome.SKIPPED, Reason.CHANGED),
        GroupResult(B, Outcome.FAILED, Reason.PARTIALLY_DELETED, 2, 1, 40),
        GroupResult(C, Outcome.FAILED, Reason.DELETE_FAILED, 0, 3),
        deleted(D, reported_bytes=2),
    ]
    env.add("claude", [A, B, C, D], script=script)
    report = await env.run()
    (claude,) = report.backends
    assert claude.results == tuple(script)
    assert [claude.count(outcome) for outcome in Outcome] == [1, 1, 2, 0]
    assert claude.released == SizeTotal(known_bytes=42, unknown_groups=0)
    assert claude.notices == ()
    assert report.exit_code == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("ending", "reason"),
    [
        ([RuntimeError(SECRET)], Reason.EXECUTION_FAILED),
        ([CleanupError(Reason.TIMEOUT)], Reason.TIMEOUT),
        ([], Reason.EXECUTION_INCOMPLETE),
    ],
)
async def test_early_end_keeps_results_and_continues(env, ending, reason):
    env.add("claude", [A, B], script=[deleted(A), *ending])
    env.add("codex", [C])
    report = await env.run()
    claude, codex = report.backends
    assert claude.count(Outcome.DELETED) == 1
    assert claude.unprocessed_groups == 1
    assert reasons(claude.notices) == [reason]
    assert codex.count(Outcome.DELETED) == 1
    assert report.exit_code == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stage", "error", "reason"),
    [
        ("factory", RuntimeError(SECRET), Reason.BACKEND_UNAVAILABLE),
        ("open", OSError(SECRET), Reason.PROFILE_UNAVAILABLE),
        ("open", CleanupError(Reason.PROFILE_MISSING), Reason.PROFILE_MISSING),
        ("scan", RuntimeError(SECRET), Reason.SCAN_FAILED),
        (
            "scan",
            CleanupError(Reason.ISOLATION_UNVERIFIED),
            Reason.ISOLATION_UNVERIFIED,
        ),
    ],
)
async def test_unusable_backend_does_not_block_others(env, stage, error, reason):
    broken = env.add("claude", [A])
    env.add("codex", [B])
    if stage == "factory":

        def fail():
            raise error

        env.factories["claude"] = fail
    elif stage == "open":
        env.profiles.open_errors["claude"] = error
    else:
        broken.scan_error = error
    report = await env.run()
    shown = env.ui.previews[0].backends[0]
    assert (shown.scanned, shown.groups) == (False, 0)
    assert reasons(shown.notices) == [reason]
    assert broken.executed == []
    assert report.backends[1].count(Outcome.DELETED) == 1
    assert report.exit_code == 1


@pytest.mark.asyncio
async def test_incomplete_scan_still_offers_verified_groups(env):
    env.add("claude", [A], notices=[Notice("claude", Reason.SCAN_INCOMPLETE)])
    report = await env.run()
    assert env.ui.previews[0].backends[0].scanned
    assert report.backends[0].count(Outcome.DELETED) == 1
    assert report.exit_code == 1


def candidate(root, members, latest_ns=WINDOW.cutoff_ns - 1):
    return Candidate(root, frozenset(members), latest_ns, None, SECRET)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changes",
    [
        {"profile": ProfileKey("codex", 1, 10)},
        {"profile": ProfileKey("claude", 1, 99)},
        {"window": parse_window("29d", STARTED)},
        {"groups": (candidate(A, {A}, WINDOW.cutoff_ns),)},
        {"groups": (candidate(A, {B}),)},
        {"groups": (candidate(A, {A}), candidate(A, {A}))},
        {"groups": (candidate(A, {A, C}), candidate(B, {B, C}))},
        {"groups": [candidate(A, {A})]},
        {"notices": (Notice("codex", Reason.RECENT),)},
    ],
)
async def test_inconsistent_plan_is_never_offered(env, changes):
    def make_plan(plan):
        fields = {
            "profile": plan.profile,
            "window": plan.window,
            "groups": plan.groups,
            "notices": plan.notices,
        }
        return Plan(**fields | changes)

    env.add("claude", [A]).make_plan = make_plan
    report = await env.run()
    (shown,) = env.ui.previews[0].backends
    assert (shown.scanned, shown.groups) == (False, 0)
    assert reasons(shown.notices) == [Reason.PLAN_INVALID]
    assert env.count("confirm") == 0
    assert report.exit_code == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (CleanupError(Reason.PROFILE_BUSY), Reason.PROFILE_BUSY),
        (OSError(SECRET), Reason.PROFILE_UNAVAILABLE),
        (None, Reason.PROFILE_CHANGED),
    ],
)
async def test_lock_or_identity_failure_skips_one_backend(env, error, reason):
    claude = env.add("claude", [A])
    env.add("codex", [B])
    if error:
        env.profiles.lock_errors["claude"] = error
    else:
        env.profiles.replaced.add("claude")
    report = await env.run()
    assert claude.executed == []
    assert reasons(report.backends[0].notices) == [reason]
    assert report.backends[0].unprocessed_groups == 1
    assert report.backends[1].count(Outcome.DELETED) == 1
    assert report.exit_code == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("report_current", [False, True])
async def test_cancellation_keeps_progress_and_starts_nothing_new(env, report_current):
    waiting = asyncio.Event()
    partial = GroupResult(B, Outcome.FAILED, Reason.INTERRUPTED, 1, 2)

    async def block():
        waiting.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            if not report_current:
                raise
        return partial

    env.add("claude", [A, B, C], script=[deleted(A), block, deleted(C)])
    codex = env.add("codex", [D])
    task = asyncio.create_task(env.run())
    async with asyncio.timeout(5):
        await waiting.wait()
        task.cancel()
        report = await task
    assert (report.status, report.exit_code) == (Status.INTERRUPTED, 130)
    expected = (deleted(A), partial) if report_current else (deleted(A),)
    assert report.backends[0].results == expected
    assert report.backends[0].unprocessed_groups == 3 - len(expected)
    assert report.backends[1].unprocessed_groups == 1
    assert codex.executed == []
    assert task.cancelling() == 0


@pytest.mark.asyncio
async def test_cancellation_wins_over_a_cleaner_error(env):
    waiting = asyncio.Event()

    async def block():
        waiting.set()
        try:
            await asyncio.Event().wait()
        finally:
            raise RuntimeError(SECRET)

    env.add("claude", [A], script=[block])
    codex = env.add("codex", [B])
    task = asyncio.create_task(env.run())
    async with asyncio.timeout(5):
        await waiting.wait()
        task.cancel()
        report = await task
    assert report.exit_code == 130
    assert codex.executed == []


@pytest.mark.asyncio
async def test_cancellation_between_groups_stops_a_cleaner_that_never_waits(env):
    async def cancel_after_this():
        task = asyncio.current_task()
        assert task is not None
        task.cancel()
        return deleted(A)

    env.add("claude", [A, B], script=[cancel_after_this, deleted(B)])
    report = await asyncio.create_task(env.run())
    assert report.exit_code == 130
    assert report.backends[0].results == (deleted(A),)


@pytest.mark.asyncio
async def test_interrupt_marked_during_the_prompt_prevents_execution(env):
    cleaner = env.add("claude", [A])

    def confirm():
        task = asyncio.current_task()
        assert task is not None
        task.cancel()
        return True

    env.ui.answer = confirm
    report = await asyncio.create_task(env.run())
    assert report.exit_code == 130
    assert cleaner.executed == []
    assert env.count("lock") == 0


@pytest.mark.asyncio
async def test_interrupted_scan_shows_no_preview(env):
    env.add("claude", [A])
    env.add("codex").scan_error = KeyboardInterrupt()
    env.add("agy", [B])
    report = await env.run()
    assert report.exit_code == 130
    assert env.ui.previews == []
    assert [item.preview.scanned for item in report.backends] == [True, False, False]
    assert ("open", "agy") not in env.events


@pytest.mark.asyncio
async def test_empty_selection_is_rejected(env):
    with pytest.raises(ValueError):
        await run_cleanup(
            WINDOW, (), cleaners={}, profiles=env.profiles, ui=env.ui, dry_run=True
        )


def test_public_records_accept_only_fixed_reasons():
    invalid = cast(Reason, SECRET)  # emulate an untyped adapter
    with pytest.raises(ValueError):
        Notice("claude", invalid)
    with pytest.raises(ValueError):
        CleanupError(invalid)
    with pytest.raises(ValueError):
        GroupResult(A, Outcome.FAILED, invalid)
    assert all(reason.text for reason in Reason)


@pytest.mark.parametrize(
    "fields",
    [
        {"outcome": Outcome.FAILED},
        {"outcome": Outcome.DELETED, "remaining_items": 1},
        {"outcome": Outcome.DELETED, "reported_bytes": -1},
        {"outcome": Outcome.DELETED, "removed_items": True},
        {"outcome": Outcome.SKIPPED, "reason": Reason.CHANGED, "removed_items": 1},
    ],
)
def test_contradictory_group_results_are_rejected(fields):
    with pytest.raises(ValueError):
        GroupResult(A, **fields)
