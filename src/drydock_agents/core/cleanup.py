"""Two-phase cleanup of native worker conversations, independent of any harness.

Scan every selected backend, show one preview, ask once, then run only the plans
that were shown. Public summaries carry counts, IDs and fixed reasons. Native
output and exception text never leave the adapter through this module.
"""

from __future__ import annotations

import asyncio
import os
import re
from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Awaitable,
    Callable,
    Collection,
    Iterable,
    Mapping,
)
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

from drydock_agents.core.errors import WorkerError, diagnostic
from drydock_agents.core.settings import BACKENDS_ENV, load_enabled_backends

NS_PER_SECOND = 10**9
NS_PER_DAY = 86_400 * NS_PER_SECOND

# Bound the digits before int() sees them. The date check below is the real limit.
_WINDOW_RE = re.compile(r"([1-9][0-9]*)d", re.ASCII)
_MAX_DAY_DIGITS = 9
_EARLIEST_NS = int(datetime.min.replace(tzinfo=UTC).timestamp()) * NS_PER_SECOND


class Reason(StrEnum):
    """Stable codes shared by every adapter. Text comes only from _REASON_TEXT."""

    # Normal retention
    RECENT = "recent"
    SHARED_DATA_KEPT = "shared_data_kept"
    # Backend or profile cannot be used
    BACKEND_UNAVAILABLE = "backend_unavailable"
    PROFILE_MISSING = "profile_missing"
    PROFILE_UNAVAILABLE = "profile_unavailable"
    PROFILE_CHANGED = "profile_changed"
    PROFILE_BUSY = "profile_busy"
    LOCK_FAILED = "lock_failed"
    ISOLATION_UNVERIFIED = "isolation_unverified"
    # Scan or revalidation
    SCAN_FAILED = "scan_failed"
    SCAN_INCOMPLETE = "scan_incomplete"
    PLAN_INVALID = "plan_invalid"
    UNRECOGNIZED = "unrecognized"
    PERMISSION_DENIED = "permission_denied"
    CONFLICT = "conflict"
    TIME_UNKNOWN = "time_unknown"
    ACTIVE = "active"
    CHANGED = "changed"
    MISSING = "missing"
    # Execution
    TIMEOUT = "timeout"
    DELETE_FAILED = "delete_failed"
    PARTIALLY_DELETED = "partially_deleted"
    EXECUTION_FAILED = "execution_failed"
    EXECUTION_INCOMPLETE = "execution_incomplete"
    RESULT_UNKNOWN = "result_unknown"
    RESULT_MISMATCH = "result_mismatch"
    RESULT_DUPLICATE = "result_duplicate"
    INTERRUPTED = "interrupted"

    @property
    def text(self) -> str:
        return _REASON_TEXT[self]


_REASON_TEXT = {
    Reason.RECENT: "Active at or after the cutoff. Kept.",
    Reason.SHARED_DATA_KEPT: "Data that other conversations may share was kept.",
    Reason.BACKEND_UNAVAILABLE: "The backend is not available for cleanup.",
    Reason.PROFILE_MISSING: "The dedicated worker profile does not exist.",
    Reason.PROFILE_UNAVAILABLE: "The dedicated worker profile cannot be used.",
    Reason.PROFILE_CHANGED: "The worker profile was replaced after the preview.",
    Reason.PROFILE_BUSY: "The worker profile is in use. Try again later.",
    Reason.LOCK_FAILED: "The worker profile could not be locked.",
    Reason.ISOLATION_UNVERIFIED: "Storage inside the worker profile could not be confirmed.",
    Reason.SCAN_FAILED: "The conversations could not be scanned.",
    Reason.SCAN_INCOMPLETE: "The scan did not cover every conversation.",
    Reason.PLAN_INVALID: "The scan returned an inconsistent plan.",
    Reason.UNRECOGNIZED: "Conversation data has an unrecognized format.",
    Reason.PERMISSION_DENIED: "Conversation data could not be accessed.",
    Reason.CONFLICT: "Conversation records conflict with each other.",
    Reason.TIME_UNKNOWN: "The last activity time could not be determined.",
    Reason.ACTIVE: "The conversation is in use.",
    Reason.CHANGED: "The conversation changed after the preview.",
    Reason.MISSING: "The conversation no longer exists.",
    Reason.TIMEOUT: "The operation reached its time limit.",
    Reason.DELETE_FAILED: "The conversation could not be deleted.",
    Reason.PARTIALLY_DELETED: "Only part of the conversation was deleted.",
    Reason.EXECUTION_FAILED: "Cleanup stopped early. The conversation in progress may be partly deleted.",
    Reason.EXECUTION_INCOMPLETE: "Cleanup ended without a result for every conversation.",
    Reason.RESULT_UNKNOWN: "The deletion result could not be confirmed. Run a new preview.",
    Reason.RESULT_MISMATCH: "Cleanup reported a conversation outside the confirmed plan.",
    Reason.RESULT_DUPLICATE: "Cleanup reported the same conversation more than once.",
    Reason.INTERRUPTED: "Cleanup was interrupted. A conversation in progress may be partly deleted.",
}


class Outcome(StrEnum):
    DELETED = "deleted"
    SKIPPED = "skipped"
    FAILED = "failed"
    UNKNOWN = "unknown"


class Status(StrEnum):
    PREVIEWED = "previewed"
    EMPTY = "empty"
    DECLINED = "declined"
    UNCONFIRMED = "unconfirmed"
    EXECUTED = "executed"
    INTERRUPTED = "interrupted"


class CleanupError(Exception):
    """Report a known reason from a profile or cleaner without native details."""

    def __init__(self, reason: Reason):
        self.reason = Reason(reason)
        super().__init__(self.reason.value)


def executable_identity(path: str) -> tuple[int, int, int, int]:
    """Bind native cleanup to the executable used to produce its preview."""
    if not Path(path).is_absolute():
        raise CleanupError(Reason.BACKEND_UNAVAILABLE)
    try:
        info = os.stat(path)
    except OSError as exc:
        raise CleanupError(Reason.BACKEND_UNAVAILABLE) from exc
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _check_count(value: int | None) -> None:
    if value is not None and (type(value) is not int or value < 0):
        raise ValueError("Expected a nonnegative integer or None")


@dataclass(frozen=True)
class Window:
    days: int
    started_ns: int
    cutoff_ns: int

    def expired(self, latest_ns: int) -> bool:
        return latest_ns < self.cutoff_ns


@dataclass(frozen=True)
class ProfileKey:
    backend: str
    device: int
    inode: int


@dataclass(frozen=True)
class ProfileHandle:
    """An open profile. Valid only inside the context manager that produced it."""

    path: Path
    fd: int
    key: ProfileKey


@dataclass(frozen=True)
class Candidate[T]:
    root: UUID
    members: frozenset[UUID]  # includes root
    latest_ns: int  # latest possible activity at source precision
    estimated_bytes: int | None
    evidence: T = field(repr=False)  # immutable, adapter-private

    def __post_init__(self) -> None:
        _check_count(self.estimated_bytes)


@dataclass(frozen=True)
class Notice:
    backend: str
    reason: Reason
    groups: int | None = None  # None when the affected count is unknown
    incomplete: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "reason", Reason(self.reason))
        _check_count(self.groups)

    @property
    def message(self) -> str:
        return self.reason.text


@dataclass(frozen=True)
class Plan[T]:
    profile: ProfileKey
    window: Window
    groups: tuple[Candidate[T], ...]
    notices: tuple[Notice, ...]


@dataclass(frozen=True)
class GroupResult:
    """One outcome. Every outcome except deleted needs a reason."""

    root: UUID
    outcome: Outcome
    reason: Reason | None = None
    removed_items: int | None = None
    remaining_items: int | None = None
    reported_bytes: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "outcome", Outcome(self.outcome))
        if self.reason is not None:
            object.__setattr__(self, "reason", Reason(self.reason))
        elif self.outcome is not Outcome.DELETED:
            raise ValueError("A group that was not deleted needs a reason")
        for value in (self.removed_items, self.remaining_items, self.reported_bytes):
            _check_count(value)
        if self.outcome is Outcome.DELETED and self.remaining_items:
            raise ValueError("A deleted group cannot have remaining items")
        if self.outcome is Outcome.SKIPPED and (
            self.removed_items or self.reported_bytes
        ):
            raise ValueError("A skipped group cannot have removed items")


class Cleaner[T](Protocol):
    async def scan(self, profile: ProfileHandle, window: Window) -> Plan[T]: ...

    def execute(
        self, profile: ProfileHandle, plan: Plan[T]
    ) -> AsyncIterator[GroupResult]:
        """Yield one result per group as an async generator.

        When cancelled, a cleaner may yield the result of the group in progress
        before it stops. No further group starts after that result.
        """
        ...


class ProfileAccess(Protocol):
    """Open or lock an existing profile. Raise CleanupError for known failures."""

    def open(self, backend: str) -> AbstractAsyncContextManager[ProfileHandle]: ...

    def exclusive(
        self, key: ProfileKey
    ) -> AbstractAsyncContextManager[ProfileHandle]: ...


@dataclass(frozen=True)
class SizeTotal:
    """Sum of known sizes. None means that no size is known."""

    known_bytes: int | None
    unknown_groups: int

    @classmethod
    def of(cls, sizes: Iterable[int | None]) -> SizeTotal:
        values = tuple(sizes)
        known = [value for value in values if value is not None]
        return cls(
            known_bytes=sum(known) if known or not values else None,
            unknown_groups=len(values) - len(known),
        )


@dataclass(frozen=True)
class BackendPreview:
    backend: str
    scanned: bool  # False separates an unusable backend from an empty one
    groups: int
    estimated: SizeTotal
    notices: tuple[Notice, ...]

    @property
    def complete(self) -> bool:
        return self.scanned and not any(notice.incomplete for notice in self.notices)


@dataclass(frozen=True)
class PreviewSummary:
    window: Window
    dry_run: bool
    backends: tuple[BackendPreview, ...]

    @property
    def groups(self) -> int:
        return sum(item.groups for item in self.backends)


@dataclass(frozen=True)
class BackendReport:
    preview: BackendPreview
    results: tuple[GroupResult, ...]
    notices: tuple[Notice, ...]  # execution only; scan notices stay in preview

    @property
    def backend(self) -> str:
        return self.preview.backend

    @property
    def unprocessed_groups(self) -> int:
        """Previewed groups without a result. They are never counted as deleted."""
        return self.preview.groups - len(self.results)

    @property
    def released(self) -> SizeTotal:
        return SizeTotal.of(
            result.reported_bytes
            for result in self.results
            if result.outcome is not Outcome.SKIPPED
            and (result.removed_items != 0 or result.reported_bytes is not None)
        )

    def count(self, outcome: Outcome) -> int:
        return sum(result.outcome is outcome for result in self.results)


@dataclass(frozen=True)
class CleanupReport:
    window: Window
    status: Status
    backends: tuple[BackendReport, ...]

    @property
    def exit_code(self) -> int:
        if self.status is Status.INTERRUPTED:
            return 130
        if self.status is Status.UNCONFIRMED:
            return 1
        for item in self.backends:
            if (
                not item.preview.complete
                or any(notice.incomplete for notice in item.notices)
                or item.count(Outcome.DELETED) != len(item.results)
                or (self.status is Status.EXECUTED and item.unprocessed_groups)
            ):
                return 1
        return 0


class CleanupUI(Protocol):
    def show_preview(self, summary: PreviewSummary) -> None: ...

    def confirm(self) -> bool:
        """Return the decision. Raise EOFError when no terminal can answer."""
        ...

    def show_result(self, report: CleanupReport) -> None: ...


def interval_end_ns(seconds: int, precision_seconds: int = 1) -> int:
    """Return the last nanosecond covered by a truncated timestamp.

    Use 60 as the precision for a timestamp that only shows minutes.
    """
    return (seconds + precision_seconds) * NS_PER_SECOND - 1


def _usage_error(reason: str, setting: str, command: str = "cleanup") -> WorkerError:
    return WorkerError(
        diagnostic(
            "invalid_cli_usage",
            reason=reason,
            command=f"dry-worker {command}",
            field=setting,
        )
    )


def parse_window(raw: str, started_ns: int) -> Window:
    match = _WINDOW_RE.fullmatch(raw)
    if match is None:
        raise _usage_error(
            "--older-than needs a positive whole number of days followed by d, "
            "for example --older-than 7d.",
            "--older-than",
        )
    digits = match[1]
    if len(digits) <= _MAX_DAY_DIGITS:
        days = int(digits)
        cutoff_ns = started_ns - days * NS_PER_DAY
        if cutoff_ns >= _EARLIEST_NS:
            return Window(days=days, started_ns=started_ns, cutoff_ns=cutoff_ns)
    raise _usage_error(
        "--older-than is too large. Use a smaller number of days, "
        "for example --older-than 30d.",
        "--older-than",
    )


def select_backends(
    requested: str | None, supported: Collection[str], command: str = "cleanup"
) -> tuple[str, ...]:
    """Use the named backend even when it is disabled, or the enabled list."""
    if requested is not None:
        if requested not in supported:
            raise _usage_error(
                f"--backend must be one of: {', '.join(supported)}.",
                "--backend",
                command,
            )
        return (requested,)
    selected = load_enabled_backends(supported, override=os.environ.get(BACKENDS_ENV))
    if not selected:
        raise _usage_error(
            "No backends are enabled. Name one with --backend, "
            f"choosing from: {', '.join(supported)}.",
            "--backend",
            command,
        )
    return selected


@dataclass(frozen=True)
class _BoundPlan[T]:
    """Keep a plan with the cleaner that produced its private evidence."""

    cleaner: Cleaner[T]
    plan: Plan[T]

    def execute(self, profile: ProfileHandle) -> AsyncIterator[GroupResult]:
        return self.cleaner.execute(profile, self.plan)


@dataclass
class _Progress:
    """Results recorded so far. Survives failures and interruption."""

    backend: str
    preview: BackendPreview | None = None
    bound: _BoundPlan[Any] | None = None
    results: dict[UUID, GroupResult] = field(default_factory=dict)
    notices: list[Notice] = field(default_factory=list)

    def note(self, reason: Reason) -> None:
        self.notices.append(Notice(self.backend, reason))

    def scan_failed(self, reason: Reason) -> BackendPreview:
        return BackendPreview(
            backend=self.backend,
            scanned=False,
            groups=0,
            estimated=SizeTotal(known_bytes=None, unknown_groups=0),
            notices=(Notice(self.backend, reason),),
        )

    def record(self, result: GroupResult, approved: frozenset[UUID]) -> bool:
        """Store one result and return whether this backend may continue."""
        if not isinstance(result, GroupResult) or result.root not in approved:
            self.note(Reason.RESULT_MISMATCH)
            return False
        if (previous := self.results.get(result.root)) is not None:
            if result != previous:
                # Contradictory reports cannot support a success or a size.
                self.results[result.root] = replace(
                    previous,
                    outcome=Outcome.UNKNOWN,
                    reason=Reason.RESULT_UNKNOWN,
                    removed_items=None,
                    remaining_items=None,
                    reported_bytes=None,
                )
            self.note(Reason.RESULT_DUPLICATE)
            return False
        self.results[result.root] = result
        return result.outcome is not Outcome.UNKNOWN

    def report(self) -> BackendReport:
        return BackendReport(
            preview=self.preview or self.scan_failed(Reason.INTERRUPTED),
            results=tuple(self.results.values()),
            notices=tuple(self.notices),
        )


def _failure_reason(exc: Exception, fallback: Reason) -> Reason:
    return exc.reason if isinstance(exc, CleanupError) else fallback


def _check_plan(plan: Plan[Any], profile: ProfileKey, window: Window) -> None:
    if plan.profile != profile or plan.window != window:
        raise CleanupError(Reason.PLAN_INVALID)
    if not isinstance(plan.groups, tuple) or not isinstance(plan.notices, tuple):
        raise CleanupError(Reason.PLAN_INVALID)
    seen: set[UUID] = set()
    for group in plan.groups:
        if (
            not isinstance(group.members, frozenset)
            or group.root not in group.members
            or not seen.isdisjoint(group.members)
            or not window.expired(group.latest_ns)
        ):
            raise CleanupError(Reason.PLAN_INVALID)
        seen |= group.members
    if any(notice.backend != profile.backend for notice in plan.notices):
        raise CleanupError(Reason.PLAN_INVALID)


async def _scan(
    progress: _Progress,
    window: Window,
    cleaners: Mapping[str, Callable[[], Cleaner[Any]]],
    profiles: ProfileAccess,
) -> None:
    backend = progress.backend
    fallback = Reason.BACKEND_UNAVAILABLE
    try:
        cleaner = cleaners[backend]()
        fallback = Reason.PROFILE_UNAVAILABLE
        async with profiles.open(backend) as profile:
            if profile.key.backend != backend:
                raise CleanupError(Reason.PROFILE_UNAVAILABLE)
            fallback = Reason.SCAN_FAILED
            plan = await cleaner.scan(profile, window)
            _check_plan(plan, profile.key, window)
    except Exception as exc:
        # Exception text may hold native output or paths. Keep only the reason.
        progress.preview = progress.scan_failed(_failure_reason(exc, fallback))
        return
    progress.bound = _BoundPlan(cleaner, plan)
    progress.preview = BackendPreview(
        backend=backend,
        scanned=True,
        groups=len(plan.groups),
        estimated=SizeTotal.of(group.estimated_bytes for group in plan.groups),
        notices=plan.notices,
    )


async def _execute(
    progress: _Progress,
    bound: _BoundPlan[Any],
    profiles: ProfileAccess,
    checkpoint: Callable[[], Awaitable[None]],
) -> None:
    key = bound.plan.profile
    approved = frozenset(group.root for group in bound.plan.groups)
    fallback = Reason.PROFILE_UNAVAILABLE
    stopped = False
    try:
        async with profiles.exclusive(key) as profile:
            if profile.key != key:
                raise CleanupError(Reason.PROFILE_CHANGED)
            await checkpoint()
            fallback = Reason.EXECUTION_FAILED
            results = bound.execute(profile)
            try:
                async for result in results:
                    if not progress.record(result, approved):
                        stopped = True
                        break
                    await checkpoint()
            finally:
                # Close native processes before the profile lock is released.
                if isinstance(results, AsyncGenerator):
                    await results.aclose()
    except Exception as exc:
        progress.note(_failure_reason(exc, fallback))
    else:
        if not stopped and len(progress.results) < len(approved):
            progress.note(Reason.EXECUTION_INCOMPLETE)


async def _run(
    window: Window,
    states: list[_Progress],
    *,
    cleaners: Mapping[str, Callable[[], Cleaner[Any]]],
    profiles: ProfileAccess,
    ui: CleanupUI,
    dry_run: bool,
    checkpoint: Callable[[], Awaitable[None]],
) -> Status:
    for progress in states:
        await _scan(progress, window, cleaners, profiles)
        await checkpoint()
    summary = PreviewSummary(
        window=window,
        dry_run=dry_run,
        backends=tuple(item.preview for item in states if item.preview is not None),
    )
    ui.show_preview(summary)
    if dry_run:
        return Status.PREVIEWED
    if not summary.groups:
        return Status.EMPTY
    try:
        confirmed = ui.confirm()
    except EOFError:
        return Status.UNCONFIRMED
    # Ctrl+C during a blocking prompt may only mark the task as cancelled.
    await checkpoint()
    if confirmed is not True:
        return Status.DECLINED
    for progress in states:
        if progress.bound is not None and progress.bound.plan.groups:
            await _execute(progress, progress.bound, profiles, checkpoint)
            await checkpoint()
    return Status.EXECUTED


async def run_cleanup(
    window: Window,
    selected: Collection[str],
    *,
    cleaners: Mapping[str, Callable[[], Cleaner[Any]]],
    profiles: ProfileAccess,
    ui: CleanupUI,
    dry_run: bool,
) -> CleanupReport:
    """Preview, confirm once, and execute the previewed plans.

    Interruption returns a report with exit code 130 so that finished work is
    still visible. The caller displays the report.
    """
    if not selected:
        raise ValueError("Select at least one backend")
    task = asyncio.current_task()
    assert task is not None
    already_cancelling = task.cancelling()

    async def checkpoint() -> None:
        await asyncio.sleep(0)
        # A cleaner may have absorbed the cancellation to report its last group.
        if task.cancelling() > already_cancelling:
            raise asyncio.CancelledError

    states = [_Progress(backend) for backend in dict.fromkeys(selected)]
    try:
        status = await _run(
            window,
            states,
            cleaners=cleaners,
            profiles=profiles,
            ui=ui,
            dry_run=dry_run,
            checkpoint=checkpoint,
        )
    except asyncio.CancelledError, KeyboardInterrupt:
        status = Status.INTERRUPTED
        while task.cancelling() > already_cancelling:
            task.uncancel()
    return CleanupReport(
        window=window,
        status=status,
        backends=tuple(progress.report() for progress in states),
    )
