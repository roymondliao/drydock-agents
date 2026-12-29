"""Codex deletion against the fake app-server. The real Codex never runs."""

import asyncio
from contextlib import asynccontextmanager

import pytest
from test_codex_cleanup_list import (
    SECRET,
    WINDOW,
    A,
    B,
    C,
    D,
    E,
    native_threads,
    server,  # noqa: F401
    thread,
    wait_for_calls,
)

from drydock_agents.core.cleanup import (
    CleanupError,
    GroupResult,
    Outcome,
    Reason,
    run_cleanup,
)

A_DELETED = GroupResult(A, Outcome.DELETED, removed_items=3, remaining_items=0)
D_DELETED = GroupResult(D, Outcome.DELETED, removed_items=1, remaining_items=0)


class Session:
    """Confirm one preview through the real coordinator."""

    def __init__(self, server):  # noqa: F811
        self.server = server
        self.cleaner = server.cleaner()
        self.change = lambda: None
        self.stopped_at_unlock = False

    @asynccontextmanager
    async def open(self, backend):
        yield self.server.handle()

    @asynccontextmanager
    async def exclusive(self, key):
        try:
            yield self.server.handle()
        finally:
            self.server.assert_stopped()
            self.stopped_at_unlock = True

    def show_preview(self, summary):
        self.preview = summary

    def confirm(self):
        self.change()
        return True

    def show_result(self, report):
        raise AssertionError("The caller displays the final report")

    async def run(self):
        report = await run_cleanup(
            WINDOW,
            ("codex",),
            cleaners={"codex": lambda: self.cleaner},
            profiles=self,
            ui=self,
            dry_run=False,
        )
        assert "SECRET" not in repr((self.preview, report))
        return report

    @property
    def deletions(self):
        return [item["threadId"] for item in self.server.calls("thread/delete")]


@pytest.fixture
def session(server):  # noqa: F811
    server.set(*native_threads(35))
    return Session(server)


@pytest.mark.asyncio
async def test_only_the_approved_root_is_sent(session):
    plan = await session.cleaner.scan(session.server.handle(), WINDOW)
    approved = type(plan)(
        plan.profile,
        plan.window,
        tuple(group for group in plan.groups if group.root == A),
        (),
    )
    execution = session.cleaner.execute(session.server.handle(), approved)
    assert [result async for result in execution] == [A_DELETED]
    assert session.deletions == [str(A)]
    assert session.server.remaining == {D}


@pytest.mark.asyncio
async def test_each_tree_counts_once_and_size_stays_unknown(session):
    report = await session.run()
    (codex,) = report.backends
    assert codex.results == (A_DELETED, D_DELETED)
    assert (codex.released.known_bytes, codex.released.unknown_groups) == (None, 2)
    assert report.exit_code == 0
    assert session.deletions == [str(A), str(D)]
    assert session.server.remaining == set()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("threads", "reason"),
    [
        ([*native_threads(35), thread(E, 40, B)], Reason.CHANGED),
        ([*native_threads(35), thread(E, 40, B, archived=True)], Reason.CHANGED),
        (native_threads(34), Reason.CHANGED),
        (native_threads(1), Reason.CHANGED),
        (
            [
                thread(A, 40),
                thread(D, 34),
                thread(B, 38, A),
                thread(C, 35, A, archived=True),
            ],
            Reason.CHANGED,
        ),
        (
            [
                thread(A, 40, status={"type": "active"}),
                thread(D, 34),
                thread(B, 38, A),
                thread(C, 35, B, archived=True),
            ],
            Reason.ACTIVE,
        ),
        ([thread(D, 34)], Reason.MISSING),
    ],
)
async def test_changed_tree_is_skipped_and_others_continue(session, threads, reason):
    session.change = lambda: session.server.set(*threads)
    (codex,) = (await session.run()).backends
    assert codex.results == (GroupResult(A, Outcome.SKIPPED, reason), D_DELETED)
    assert session.deletions == [str(D)]


@pytest.mark.asyncio
async def test_new_expired_tree_waits_for_the_next_preview(session):
    session.change = lambda: session.server.set(*native_threads(35), thread(E, 90))
    (codex,) = (await session.run()).backends
    assert codex.results == (A_DELETED, D_DELETED)
    assert session.server.remaining == {E}


@pytest.mark.asyncio
async def test_unclear_listing_after_confirmation_sends_nothing(session):
    session.change = lambda: session.server.set(*native_threads(35), thread(B, 1, D))
    (codex,) = (await session.run()).backends
    assert codex.results == ()
    assert [notice.reason for notice in codex.notices] == [Reason.CHANGED]
    assert session.deletions == []


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["reply_first", "silent"])
async def test_late_or_missing_notifications_do_not_resend(session, fault):
    session.server.set(delete_fault=fault)
    (codex,) = (await session.run()).backends
    assert codex.results == (A_DELETED, D_DELETED)
    assert session.deletions == [str(A), str(D)]


@pytest.mark.asyncio
async def test_remaining_member_is_a_partial_failure(session):
    session.server.set(keep=[str(A)])
    (codex,) = (await session.run()).backends
    partial = GroupResult(A, Outcome.FAILED, Reason.PARTIALLY_DELETED, 2, 1)
    assert codex.results == (partial, D_DELETED)


@pytest.mark.asyncio
async def test_native_error_is_a_failure_without_its_text(session):
    session.server.set(delete_fault="error")
    report = await session.run()
    assert report.backends[0].results == (
        GroupResult(A, Outcome.FAILED, Reason.DELETE_FAILED, 0, 3),
        GroupResult(D, Outcome.FAILED, Reason.DELETE_FAILED, 0, 1),
    )
    assert report.exit_code == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", [None, "reply_first"])
async def test_unapproved_notification_stops_the_backend(session, fault):
    session.server.set(delete_fault=fault, extra_notices=[str(E)])
    (codex,) = (await session.run()).backends
    assert codex.results == (
        GroupResult(A, Outcome.UNKNOWN, Reason.RESULT_MISMATCH, 3, 0),
    )
    assert session.deletions == [str(A)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fault", "keep", "expected"),
    [
        ("die", [], A_DELETED),
        ("die", [str(A)], GroupResult(A, Outcome.FAILED, Reason.PARTIALLY_DELETED, 2, 1)),
        ("die_before", [], GroupResult(A, Outcome.FAILED, Reason.DELETE_FAILED, 0, 3)),
        ("hang", [], A_DELETED),
    ],
)  # fmt: skip
async def test_lost_reply_is_checked_once_and_never_resent(
    session, fault, keep, expected
):
    session.cleaner.request_timeout = 1.5
    session.server.set(*native_threads(35)[:1], *native_threads(35)[2:])
    session.server.set(delete_fault=fault, keep=keep)
    (codex,) = (await session.run()).backends
    assert codex.results == (expected,)
    assert session.deletions == [str(A)]
    # One scan, one deletion and one check
    assert len(session.server.starts) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("options", [
    {"delete_fault": "list_breaks"},
    {"delete_fault": "lie", "keep": [str(A)]},
])  # fmt: skip
async def test_unresolved_result_stops_with_earlier_progress(session, options):
    # The extra threads keep a second page for the broken listing.
    extra = [thread(E, 1), thread(C, 1)]
    session.server.set(thread(D, 40), thread(A, 40), thread(B, 40), *extra)
    execute = session.cleaner.execute

    async def break_after_first(profile, plan):
        async for result in execute(profile, plan):
            yield result
            session.server.set(**options)

    session.cleaner.execute = break_after_first
    report = await session.run()
    (codex,) = report.backends
    assert codex.results == (
        D_DELETED,
        GroupResult(A, Outcome.UNKNOWN, Reason.RESULT_UNKNOWN),
    )
    assert codex.unprocessed_groups == 1
    assert report.exit_code == 1
    assert session.deletions == [str(D), str(A)]
    # One scan, two deletions and one check
    assert len(session.server.starts) == 4


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["list", "delete"])
async def test_cancellation_reaps_before_unlock_and_starts_nothing(session, phase):
    if phase == "delete":
        session.server.set(delete_fault="hang")
        method, count = "thread/delete", 1
    else:
        session.change = lambda: session.server.set(page_size=1, list_fault="hang")
        method, count = "thread/list", 4  # two in the scan, then the second page
    task = asyncio.create_task(session.run())
    await wait_for_calls(session.server, method, count)
    task.cancel()
    report = await task
    assert session.stopped_at_unlock
    assert report.exit_code == 130
    expected = (GroupResult(A, Outcome.UNKNOWN, Reason.INTERRUPTED),)
    assert report.backends[0].results == (expected if phase == "delete" else ())
    assert session.deletions == ([str(A)] if phase == "delete" else [])
    assert len(session.server.starts) == 2


@pytest.mark.asyncio
async def test_plan_is_bound_to_its_profile_and_executable(session, tmp_path):
    handle = session.server.handle()
    plan = await session.cleaner.scan(handle, WINDOW)
    other = type(handle)(handle.path, -1, type(handle.key)("codex", 0, 0))
    with pytest.raises(CleanupError) as caught:
        await anext(session.cleaner.execute(other, plan))
    assert caught.value.reason is Reason.PLAN_INVALID

    session.server.executable.write_text(f"#!/bin/sh\necho '{SECRET}'\n")
    with pytest.raises(CleanupError) as caught:
        await anext(session.cleaner.execute(handle, plan))
    assert caught.value.reason is Reason.BACKEND_UNAVAILABLE
    assert session.deletions == []
