"""Find and delete expired Codex conversations through the native app-server.

Only root IDs are sent to thread/delete. Codex removes the descendants and its
own indexes. Rollout files and SQLite databases are never modified here.
"""

import asyncio
import os
import tomllib
from collections import Counter
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from drydock_agents.adapters.codex.cleanup_protocol import (
    Client,
    RequestRejected,
    ThreadRecord,
    build_groups,
    list_threads,
)
from drydock_agents.core.adapter import Command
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

BACKEND = "codex"
SYSTEM_CONFIG = Path("/etc/codex/config.toml")
STORAGE_DIRS = ("sessions", "archived_sessions", "log", "sqlite")


def _reject_link(path: Path) -> None:
    if path.is_symlink():
        raise CleanupError(Reason.ISOLATION_UNVERIFIED)


def _check_tree(directory: Path) -> None:
    def fail(error: OSError) -> None:
        raise error

    _reject_link(directory)
    if directory.exists():
        for parent, folders, files in os.walk(directory, onerror=fail):
            for child in (*folders, *files):
                _reject_link(Path(parent, child))


def _check_config(path: Path, profile: Path) -> None:
    try:
        config = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return
    named = config.get("profiles", {})
    tables = [config, *(named.values() if isinstance(named, dict) else ())]
    for table in tables:
        if not isinstance(table, dict):
            continue
        # A custom thread store may keep conversations outside the profile.
        if any(key.startswith("experimental_thread_store") for key in table):
            raise CleanupError(Reason.ISOLATION_UNVERIFIED)
        for key in ("sqlite_home", "log_dir"):
            if key not in table:
                continue
            value = table[key]
            target = Path(value) if isinstance(value, str) else Path()
            if ".." in target.parts or not target.is_relative_to(profile):
                raise CleanupError(Reason.ISOLATION_UNVERIFIED)
            if target != profile:
                _check_tree(target)
            while target != profile:
                _reject_link(target)
                target = target.parent


def check_storage(profile: ProfileHandle) -> None:
    """Reject known storage that leaves the profile before Codex can start."""
    try:
        info = profile.path.lstat()
        if (info.st_dev, info.st_ino) != (profile.key.device, profile.key.inode):
            raise CleanupError(Reason.PROFILE_CHANGED)
        _reject_link(profile.path / "config.toml")
        for config in (SYSTEM_CONFIG, profile.path / "config.toml"):
            _check_config(config, profile.path)
        for name in STORAGE_DIRS:
            _check_tree(profile.path / name)
        for entry in profile.path.iterdir():
            if ".sqlite" in entry.name or entry.suffix == ".jsonl":
                _reject_link(entry)
    except (OSError, ValueError) as exc:
        raise CleanupError(Reason.ISOLATION_UNVERIFIED) from exc


def _latest_ns(records: tuple[ThreadRecord, ...]) -> int | None:
    """Return the latest known activity of a tree."""
    times = [item.updated_at for item in records if item.updated_at is not None]
    return interval_end_ns(max(times)) if times else None


def _keep_reason(records: tuple[ThreadRecord, ...], window: Window) -> Reason | None:
    latest_ns = _latest_ns(records)
    if latest_ns is not None and not window.expired(latest_ns):
        return Reason.RECENT
    if any(item.status == "active" for item in records):
        return Reason.ACTIVE
    if any(item.updated_at is None for item in records):
        return Reason.TIME_UNKNOWN
    if any(
        item.status not in ("idle", "notLoaded") or item.ephemeral is not False
        for item in records
    ):
        return Reason.UNRECOGNIZED
    return None


@dataclass(frozen=True)
class Evidence:
    records: tuple[ThreadRecord, ...]  # the whole tree, sorted by ID
    executable: tuple[int, int, int, int]


@dataclass
class _Attempt:
    """One group in progress. It survives a lost or interrupted exchange."""

    group: Candidate[Evidence]
    window: Window
    sent: bool = False
    result: GroupResult | None = None
    before: frozenset[UUID] = frozenset()
    notified: set[UUID] = field(default_factory=set)

    async def run(self, client: Client) -> None:
        root = self.group.root
        records = await list_threads(client)
        self.before = frozenset(item.id for item in records)
        if root not in self.before:
            self.result = GroupResult(root, Outcome.SKIPPED, Reason.MISSING)
            return
        current = build_groups(records).get(root, ())
        if current != self.group.evidence.records or _keep_reason(current, self.window):
            active = any(item.status == "active" for item in current)
            reason = Reason.ACTIVE if active else Reason.CHANGED
            self.result = GroupResult(root, Outcome.SKIPPED, reason)
            return
        self.notified = client.deleted
        self.sent = True
        try:
            await client.request("thread/delete", {"threadId": str(root)})
        except RequestRejected:
            pass  # The new listing shows what the rejected request changed.
        # Notifications may follow the reply. Listing again also collects them.
        self.result = self.settle(await list_threads(client))

    def settle(self, records: tuple[ThreadRecord, ...]) -> GroupResult | None:
        """Compare a listing with the approved tree. None means a contradiction."""
        root, members = self.group.root, self.group.members
        after = {item.id for item in records}
        left = members & after
        removed = len(members) - len(left)
        if (self.notified | (self.before - after)) - members:
            return GroupResult(
                root, Outcome.UNKNOWN, Reason.RESULT_MISMATCH, removed, len(left)
            )
        if left & self.notified:
            return None
        if not left:
            return GroupResult(
                root, Outcome.DELETED, removed_items=removed, remaining_items=0
            )
        reason = Reason.PARTIALLY_DELETED if removed else Reason.DELETE_FAILED
        return GroupResult(root, Outcome.FAILED, reason, removed, len(left))


class CodexCleaner:
    def __init__(
        self,
        executable: str,
        *,
        operation_timeout: float = 30,
        request_timeout: float = 10,
    ):
        self.executable = executable
        self.operation_timeout = operation_timeout
        self.request_timeout = request_timeout

    async def _exchange(
        self, profile: ProfileHandle, use: Callable[[Client], Awaitable[None]]
    ) -> None:
        """Run one app-server and return after its process group is reaped."""

        async def exchange(
            stdout: asyncio.StreamReader, stdin: asyncio.StreamWriter
        ) -> bytes:
            client = Client(stdout, stdin, request_timeout=self.request_timeout)
            home = (await client.initialize()).get("codexHome")
            if home is not None and (
                not isinstance(home, str)
                or Path(home).resolve() != profile.path.resolve()
            ):
                raise CleanupError(Reason.ISOLATION_UNVERIFIED)
            await use(client)
            return b""

        check_storage(profile)
        limit = asyncio.timeout(self.operation_timeout)
        try:
            with TemporaryDirectory(prefix="drydock-cleanup-") as cwd:
                command = Command(
                    (self.executable, "app-server"),
                    Path(cwd),
                    {"DRY_WORKER_DEPTH": "1"},
                    exchange_input=exchange,
                )
                async with limit:
                    # The protocol proves completeness. The exit status does not,
                    # because reaping may signal a server that is already closing.
                    await run_process(apply_profile(command, BACKEND, profile.path))
        except (CleanupError, OSError) as exc:
            # Killing a server at the limit can surface as an early end of stream.
            if limit.expired():
                raise CleanupError(Reason.TIMEOUT) from exc
            if isinstance(exc, CleanupError):
                raise
            raise CleanupError(Reason.BACKEND_UNAVAILABLE) from exc

    async def _list(self, profile: ProfileHandle) -> tuple[ThreadRecord, ...]:
        records: tuple[ThreadRecord, ...] = ()

        async def use(client: Client) -> None:
            nonlocal records
            records = await list_threads(client)

        await self._exchange(profile, use)
        return records

    async def scan(self, profile: ProfileHandle, window: Window) -> Plan[Evidence]:
        executable = executable_identity(self.executable)
        groups = []
        kept: Counter[Reason] = Counter()
        for root, records in build_groups(await self._list(profile)).items():
            latest_ns = _latest_ns(records)
            if reason := _keep_reason(records, window):
                kept[reason] += 1
                continue
            assert latest_ns is not None
            groups.append(
                Candidate(
                    root=root,
                    members=frozenset(item.id for item in records),
                    latest_ns=latest_ns,
                    estimated_bytes=None,  # Codex reports no reliable size
                    evidence=Evidence(records, executable),
                )
            )
        notices = tuple(
            Notice(BACKEND, reason, count, incomplete=reason is not Reason.RECENT)
            for reason, count in kept.items()
        )
        return Plan(profile.key, window, tuple(groups), notices)

    async def execute(
        self, profile: ProfileHandle, plan: Plan[Evidence]
    ) -> AsyncGenerator[GroupResult]:
        if plan.profile != profile.key or profile.key.backend != BACKEND:
            raise CleanupError(Reason.PLAN_INVALID)
        task = asyncio.current_task()
        assert task is not None
        cancelling = task.cancelling()

        def interrupted() -> bool:
            return task.cancelling() > cancelling

        for group in plan.groups:
            if executable_identity(self.executable) != group.evidence.executable:
                raise CleanupError(Reason.BACKEND_UNAVAILABLE)
            result = await self._delete(profile, group, plan.window, interrupted)
            yield result
            if interrupted() or result.outcome is Outcome.UNKNOWN:
                return

    async def _delete(
        self,
        profile: ProfileHandle,
        group: Candidate[Evidence],
        window: Window,
        interrupted: Callable[[], bool],
    ) -> GroupResult:
        attempt = _Attempt(group, window)
        try:
            await self._exchange(profile, attempt.run)
        except CleanupError, asyncio.CancelledError:
            # Nothing was requested, so the group is still unprocessed.
            if attempt.result is None and not attempt.sent:
                raise
        if attempt.result is None and not interrupted():
            # The first server is gone. Look once more and never resend.
            try:
                attempt.result = attempt.settle(await self._list(profile))
            except CleanupError, asyncio.CancelledError:
                pass
        if attempt.result is not None:
            return attempt.result
        reason = Reason.INTERRUPTED if interrupted() else Reason.RESULT_UNKNOWN
        return GroupResult(group.root, Outcome.UNKNOWN, reason)
