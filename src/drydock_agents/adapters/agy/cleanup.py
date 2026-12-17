"""Find and delete expired agy conversations through the native command only.

Native tables are parsed strictly. Output that is truncated, unfamiliar or
inconsistent with its own totals is an error and never an empty result. Titles
are untrusted text, so only the columns before them are read.
"""

import asyncio
import os
import re
from collections.abc import AsyncGenerator
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from drydock_agents.core.adapter import Command, Output
from drydock_agents.core.cleanup import (
    Candidate,
    CleanupError,
    GroupResult,
    Notice,
    Outcome,
    Plan,
    ProfileHandle,
    Reason,
    Window,
    executable_identity,
    interval_end_ns,
)
from drydock_agents.core.execution import run_process
from drydock_agents.core.profiles import apply_profile

BACKEND = "agy"
COMMAND_TIMEOUT = 30
NATIVE_ENV = {"TZ": "UTC", "NO_COLOR": "1", "LC_ALL": "C.UTF-8", "LANG": "C.UTF-8"}

_STORAGE = (".gemini", "antigravity-cli", "conversations")
_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC

_UNITS = {"B": 0, "K": 1, "M": 2, "G": 3, "T": 4}
_SIZE = r"[0-9]{1,9}(?:\.[0-9]{1,3})? ?(?:[KMGT]i?)?B"
_NOUN = r"(?:conversation\(s\)|conversations?)"
_SUBAGENTS = r"(?:subagent\(s\)|subagents?)"
_TALLY = (
    rf"(?:(?P<main>[0-9]{{1,9}}) main {_NOUN} and (?P<sub>[0-9]{{1,9}}) {_SUBAGENTS}"
    rf"|(?P<all>[0-9]{{1,9}}) {_NOUN})"
)
_MATCHED_RE = re.compile(
    rf"Matched {_TALLY} to delete \((?P<size>{_SIZE}) on disk\)[:.]?"
)
_SAVED_RE = re.compile(
    rf"Saved conversations: (?P<all>[0-9]{{1,9}}) \(total (?P<size>{_SIZE})\):?"
)
_DELETED_RE = re.compile(rf"Deleted {_TALLY}, reclaimed (?P<size>{_SIZE})\.?")
_DRY_RUN = "Dry run only; no changes made."

# Accept only plain statements of absence. Any other word, such as one that
# describes a read failure or a narrower scope, makes the output unrecognized.
_EMPTY_RE = re.compile(
    rf"No (?:(?:saved|matching|matched) )?{_NOUN}"
    r"(?: (?:found|match|matched|matching|to|delete|clean|up|are|were|older|than"
    r"|the|given|specified|filters?|rules?|criteria|[0-9]{1,9} ?d(?:ays?)?))*\.?",
    re.IGNORECASE,
)

_ROW_RE = re.compile(
    r"(?P<branch>[  │]*[├└╰]─+[  ]*| *)"
    r"(?P<id>[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})[ \t]+"
    rf"(?P<size>{_SIZE}|[-–—]|unknown)[ \t]+"
    r"(?P<modified>[0-9]{4}-[0-9]{2}-[0-9]{2}(?P<minute> [0-9]{2}:[0-9]{2})?"
    r"|[-–—]|unknown)"
    r"(?P<gap>[ \t]+)(?P<label>\S+)(?:[ \t].*)?"
)


@dataclass(frozen=True)
class _Size:
    """A rounded native size and the most it can differ from the real one."""

    estimate: int
    slack: int


@dataclass(frozen=True)
class _Row:
    id: UUID
    parent: UUID | None
    size: _Size | None
    modified: str | None  # None when the native tool shows no time
    label: str


@dataclass(frozen=True)
class _Tree:
    """One main conversation and its descendants, main first."""

    rows: tuple[_Row, ...]
    estimated_bytes: int | None


@dataclass(frozen=True)
class AgyEvidence:
    """Everything that must be unchanged before a group may be deleted."""

    executable: tuple[int, int, int, int]
    preview: frozenset[_Row]
    listed: frozenset[tuple[UUID, str | None, _Size | None]]


def _unrecognized() -> CleanupError:
    return CleanupError(Reason.UNRECOGNIZED)


def _parse_size(text: str) -> _Size | None:
    if not text[0].isdigit():
        return None
    number = text.rstrip("KMGTiB ")
    suffix = text[len(number) :].strip()
    unit = 1024 ** _UNITS[suffix[0]]
    decimals = len(number.partition(".")[2])
    return _Size(
        estimate=round(Decimal(number) * unit),
        slack=0 if unit == 1 else -(-unit // 10**decimals),
    )


def _lines(stdout: bytes) -> list[str]:
    # Titles may hold other Unicode line separators, so do not use splitlines().
    text = stdout.decode("utf-8", errors="replace")
    lines = [line.rstrip() for line in text.split("\n") if line.strip()]
    if not lines:
        raise _unrecognized()
    return lines


def _parse_rows(lines: list[str], label: str, *, minutes: bool) -> tuple[_Row, ...]:
    if not lines:
        return ()
    if lines[0].split() != ["ID", "SIZE", "MODIFIED", label, "TITLE"]:
        raise _unrecognized()
    rows: dict[UUID, _Row] = {}
    path: list[tuple[int, UUID]] = []  # ID column and ID of each open ancestor
    base = step = gap = None
    for line in lines[1:]:
        match = _ROW_RE.fullmatch(line)
        if match is None:
            raise _unrecognized()
        identity = UUID(match["id"])
        if identity in rows:
            raise CleanupError(Reason.CONFLICT)
        column = match.start("id")
        parent = None
        if match["branch"].strip():
            while path and path[-1][0] >= column:
                path.pop()
            if not path:
                raise _unrecognized()
            indent = column - path[-1][0]
            step = step or indent
            if indent != step:  # A level is missing from the tree.
                raise _unrecognized()
            parent = path[-1][1]
        else:
            base = column if base is None else base
            if column != base:
                raise _unrecognized()
            path.clear()
        path.append((column, identity))

        modified = None
        if match["modified"][0].isdigit():
            modified = match["modified"]
            if (match["minute"] is not None) != minutes:
                raise _unrecognized()
            # Dates have a fixed width. A wider gap means an empty column, and
            # the word that follows would then come from the title.
            gap = gap or match["gap"]
            if match["gap"] != gap:
                raise _unrecognized()
        rows[identity] = _Row(
            identity, parent, _parse_size(match["size"]), modified, match["label"]
        )
    return tuple(rows.values())


def _check_count(tally: re.Match[str], rows: tuple[_Row, ...]) -> None:
    counts = tally.groupdict()
    if counts["all"] is not None:
        matches = int(counts["all"]) == len(rows)
    else:
        mains = sum(row.parent is None for row in rows)
        matches = (int(counts["main"]), int(counts["sub"])) == (
            mains,
            len(rows) - mains,
        )
    if not matches:
        raise CleanupError(Reason.SCAN_INCOMPLETE)


def _adds_up(rows: list[_Row], total: _Size) -> bool:
    sizes = [row.size for row in rows if row.size is not None]
    slack = total.slack + sum(size.slack for size in sizes)
    return (
        len(sizes) == len(rows)
        and abs(total.estimate - sum(size.estimate for size in sizes)) <= slack
    )


def parse_preview(stdout: bytes) -> dict[UUID, _Tree]:
    """Return the trees of a clean --dry-run table by main conversation ID."""
    lines = _lines(stdout)
    finished = lines[-1] == _DRY_RUN
    if finished:
        lines.pop()
    if len(lines) == 1 and _EMPTY_RE.fullmatch(lines[0]):
        return {}
    tally = _MATCHED_RE.fullmatch(lines[0]) if lines else None
    if tally is None:
        raise _unrecognized()
    if not finished:
        raise CleanupError(Reason.SCAN_INCOMPLETE)
    rows = _parse_rows(lines[1:], "ROLE", minutes=False)
    _check_count(tally, rows)

    groups: dict[UUID, list[_Row]] = {}
    for row in rows:
        if row.label != ("main" if row.parent is None else "subagent"):
            raise _unrecognized()
        if row.parent is None:
            groups[row.id] = members = []
        members.append(row)

    # A main row may show its own size or that of its tree. The table total
    # tells which, and prevents descendants from being counted twice.
    total = _parse_size(tally["size"])
    assert total is not None
    mains = [members[0] for members in groups.values()]
    own = _adds_up(list(rows), total)
    whole = _adds_up(mains, total)
    trees = {}
    for root, members in groups.items():
        counted = members if own else members[:1] if whole else []
        sizes = [row.size.estimate for row in counted if row.size is not None]
        trees[root] = _Tree(tuple(members), sum(sizes) if sizes else None)
    return trees


def parse_list(stdout: bytes) -> dict[UUID, _Row]:
    """Return every row of list --limit 0 by conversation ID."""
    lines = _lines(stdout)
    if len(lines) == 1 and _EMPTY_RE.fullmatch(lines[0]):
        return {}
    tally = _SAVED_RE.fullmatch(lines[0])
    if tally is None:
        raise _unrecognized()
    rows = _parse_rows(lines[1:], "STATUS", minutes=True)
    _check_count(tally, rows)
    return {row.id: row for row in rows}


def parse_deleted(stdout: bytes) -> tuple[int, int] | None:
    """Return the reported count and bytes, or None without one clear report."""
    text = stdout.decode("utf-8", errors="replace")
    reports = [
        match
        for line in text.split("\n")
        if (match := _DELETED_RE.fullmatch(line.strip()))
    ]
    if len(reports) != 1:
        return None
    (report,) = reports
    size = _parse_size(report["size"])
    assert size is not None
    count = report["all"]
    if count is not None:
        return int(count), size.estimate
    return int(report["main"]) + int(report["sub"]), size.estimate


def _latest_ns(modified: str) -> int:
    try:
        moment = datetime.strptime(modified, "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
    except ValueError:
        raise _unrecognized() from None
    return interval_end_ns(int(moment.timestamp()), 60)


def _assess(
    tree: _Tree,
    listing: dict[UUID, _Row],
    window: Window,
    executable: tuple[int, int, int, int],
) -> Candidate[AgyEvidence] | Reason:
    """Build a candidate, or return why the whole tree must be kept."""
    latest = []
    listed = []
    for row in tree.rows:
        current = listing.get(row.id)
        if current is None:
            return Reason.CONFLICT
        if current.label != "idle":
            return Reason.ACTIVE
        if current.modified is None or row.modified is None:
            return Reason.TIME_UNKNOWN
        # Both commands run in UTC and must agree on the day.
        if current.modified.partition(" ")[0] != row.modified:
            return Reason.CONFLICT
        latest.append(_latest_ns(current.modified))
        listed.append((row.id, current.modified, current.size))
    if not window.expired(max(latest)):
        return Reason.RECENT
    return Candidate(
        root=tree.rows[0].id,
        members=frozenset(row.id for row in tree.rows),
        latest_ns=max(latest),
        estimated_bytes=tree.estimated_bytes,
        evidence=AgyEvidence(executable, frozenset(tree.rows), frozenset(listed)),
    )


def _notices(
    kept: list[Reason], unselected: list[_Row], window: Window
) -> tuple[Notice, ...]:
    notices = [
        Notice(BACKEND, reason, kept.count(reason))
        for reason in dict.fromkeys(kept)
        if reason is not Reason.RECENT
    ]
    # The list has no roles, so unselected rows cannot be counted as groups.
    explained = any(
        row.label != "idle"
        or row.modified is None
        or not window.expired(_latest_ns(row.modified))
        for row in unselected
    )
    if unselected and not explained:
        # The native cutoff is never earlier than ours. With no recent or busy
        # conversation to protect them, these rows should have been selected.
        notices.append(Notice(BACKEND, Reason.SCAN_INCOMPLETE))
    recent = any(
        row.modified is not None and not window.expired(_latest_ns(row.modified))
        for row in unselected
    )
    if recent or Reason.RECENT in kept:
        count = None if recent else kept.count(Reason.RECENT)
        notices.append(Notice(BACKEND, Reason.RECENT, count, incomplete=False))
    return tuple(notices)


def _check_storage(profile: ProfileHandle) -> None:
    """Reject conversation storage that leaves the opened profile."""
    try:
        if not os.path.samestat(os.lstat(profile.path), os.fstat(profile.fd)):
            raise CleanupError(Reason.PROFILE_CHANGED)
        with ExitStack() as stack:
            fd = profile.fd
            for name in _STORAGE:
                try:
                    fd = os.open(name, _DIRECTORY, dir_fd=fd)
                except FileNotFoundError:
                    return  # Nothing is stored yet.
                stack.callback(os.close, fd)
                if os.fstat(fd).st_uid != os.getuid():
                    raise CleanupError(Reason.ISOLATION_UNVERIFIED)
                with os.scandir(fd) as entries:
                    for entry in entries:
                        relevant = name == _STORAGE[-1] or entry.name.startswith(
                            "conversation"
                        )
                        if relevant and entry.is_symlink():
                            raise CleanupError(Reason.ISOLATION_UNVERIFIED)
    except PermissionError as exc:
        raise CleanupError(Reason.PERMISSION_DENIED) from exc
    except OSError as exc:
        raise CleanupError(Reason.ISOLATION_UNVERIFIED) from exc


def _judge(
    group: Candidate[AgyEvidence],
    output: Output | None,
    failure: Reason | None,
    listing: dict[UUID, _Row] | None,
) -> GroupResult:
    """Combine the native report with what the list still shows."""
    if listing is None:
        reason = Reason.RESULT_UNKNOWN
        if failure is Reason.INTERRUPTED:
            reason = failure
        return GroupResult(group.root, Outcome.UNKNOWN, reason)
    remaining = len(group.members & listing.keys())
    removed = len(group.members) - remaining
    report = parse_deleted(output.stdout) if output is not None else None

    contradictory = report is not None and report[0] != removed
    if not remaining and output is not None:
        contradictory |= output.returncode != 0 or report is None
    if contradictory:
        return GroupResult(
            group.root, Outcome.UNKNOWN, Reason.RESULT_UNKNOWN, removed, remaining
        )
    reported_bytes = report[1] if report is not None else None
    if not remaining:
        return GroupResult(
            group.root, Outcome.DELETED, None, removed, 0, reported_bytes
        )
    if removed and failure is not Reason.INTERRUPTED:
        failure = Reason.PARTIALLY_DELETED
    return GroupResult(
        group.root,
        Outcome.FAILED,
        failure or Reason.DELETE_FAILED,
        removed,
        remaining,
        reported_bytes,
    )


class AgyCleaner:
    def __init__(self, executable: str, *, timeout: float = COMMAND_TIMEOUT):
        self._executable = executable
        self._timeout = timeout

    async def _run(self, profile: ProfileHandle, *args: str) -> Output:
        try:
            # A leftover empty directory must not hide the result of a deletion.
            with TemporaryDirectory(
                prefix="drydock-cleanup-", ignore_cleanup_errors=True
            ) as cwd:
                command = Command(
                    (self._executable, "conversations", *args),
                    Path(cwd),
                    env_overrides=NATIVE_ENV,
                )
                async with asyncio.timeout(self._timeout):
                    return await run_process(
                        apply_profile(command, BACKEND, profile.path)
                    )
        except TimeoutError as exc:
            raise CleanupError(Reason.TIMEOUT) from exc
        except OSError as exc:
            raise CleanupError(Reason.BACKEND_UNAVAILABLE) from exc

    async def _query(self, profile: ProfileHandle, *args: str) -> bytes:
        output = await self._run(profile, *args)
        if output.returncode != 0:
            raise CleanupError(Reason.SCAN_FAILED)
        return output.stdout

    async def _list(self, profile: ProfileHandle) -> dict[UUID, _Row]:
        return parse_list(await self._query(profile, "list", "--limit", "0"))

    async def _survey(
        self, profile: ProfileHandle, window: Window
    ) -> tuple[dict[UUID, _Tree], dict[UUID, _Row]]:
        _check_storage(profile)
        trees = parse_preview(
            await self._query(
                profile, "clean", "--older-than", f"{window.days}d", "--dry-run"
            )
        )
        return trees, await self._list(profile)

    async def scan(self, profile: ProfileHandle, window: Window) -> Plan[AgyEvidence]:
        executable = executable_identity(self._executable)
        trees, listing = await self._survey(profile, window)
        groups = []
        kept = []
        for tree in trees.values():
            assessed = _assess(tree, listing, window, executable)
            if isinstance(assessed, Reason):
                kept.append(assessed)
            else:
                groups.append(assessed)
        selected = {row.id for tree in trees.values() for row in tree.rows}
        unselected = [row for row in listing.values() if row.id not in selected]
        return Plan(
            profile=profile.key,
            window=window,
            groups=tuple(groups),
            notices=_notices(kept, unselected, window),
        )

    async def _recheck(
        self, profile: ProfileHandle, window: Window, group: Candidate[AgyEvidence]
    ) -> Reason | None:
        """Return why an approved group must be kept, or None when unchanged.

        A failed survey raises, because it says nothing about any group.
        """
        executable = executable_identity(self._executable)
        trees, listing = await self._survey(profile, window)
        if group.root not in listing:
            return Reason.MISSING
        if any(
            row.label != "idle"
            for member in group.members
            if (row := listing.get(member)) is not None
        ):
            return Reason.ACTIVE
        tree = trees.get(group.root)
        if tree is None:
            return Reason.CHANGED
        current = _assess(tree, listing, window, executable)
        if isinstance(current, Reason):
            if current in (Reason.ACTIVE, Reason.TIME_UNKNOWN):
                return current
            return Reason.CHANGED
        if current.evidence != group.evidence:
            return Reason.CHANGED

        # Naming an ID bypasses the native age filter, so confirm its reach.
        try:
            named = parse_preview(
                await self._query(profile, "clean", "--dry-run", str(group.root))
            )
            _check_storage(profile)
        except CleanupError as exc:
            return exc.reason
        if (
            named.keys() != {group.root}
            or frozenset(named[group.root].rows) != group.evidence.preview
        ):
            return Reason.CHANGED
        return None

    async def _delete(
        self, profile: ProfileHandle, group: Candidate[AgyEvidence]
    ) -> tuple[GroupResult, bool]:
        """Send one deletion, then list once. Also return whether to stop."""
        output: Output | None = None
        failure: Reason | None = None
        listing: dict[UUID, _Row] | None = None
        interrupted = False
        try:
            output = await self._run(profile, "clean", "--yes", str(group.root))
        except CleanupError as exc:
            failure = exc.reason
        except asyncio.CancelledError:
            failure = Reason.INTERRUPTED
            interrupted = True
        try:
            listing = await self._list(profile)
        except CleanupError:
            pass
        except asyncio.CancelledError:
            failure = Reason.INTERRUPTED
            interrupted = True
        return _judge(group, output, failure, listing), interrupted

    async def execute(
        self, profile: ProfileHandle, plan: Plan[AgyEvidence]
    ) -> AsyncGenerator[GroupResult]:
        if plan.profile != profile.key:
            raise CleanupError(Reason.PROFILE_CHANGED)
        for group in plan.groups:
            if executable_identity(self._executable) != group.evidence.executable:
                raise CleanupError(Reason.BACKEND_UNAVAILABLE)
            reason = await self._recheck(profile, plan.window, group)
            if reason is not None:
                yield GroupResult(group.root, Outcome.SKIPPED, reason)
                continue
            if executable_identity(self._executable) != group.evidence.executable:
                raise CleanupError(Reason.BACKEND_UNAVAILABLE)
            result, interrupted = await self._delete(profile, group)
            yield result
            if interrupted:
                raise asyncio.CancelledError
            if result.outcome is Outcome.UNKNOWN:
                return
