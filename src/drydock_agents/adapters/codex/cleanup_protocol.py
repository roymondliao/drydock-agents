"""Exchange thread list and delete requests with a local Codex app-server.

Native messages are read only here. Failures become fixed reasons, so previews,
titles and native error text never reach a plan or a report.
"""

import asyncio
import json
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from drydock_agents.core.cleanup import CleanupError, Reason

READ_SIZE = 64 * 1024
MAX_FRAME_BYTES = 64 * 1024 * 1024
PAGE_SIZE = 50
SOURCE_KINDS = ("exec", "subAgent")
STATUSES = frozenset({"notLoaded", "idle", "active", "systemError"})


class RequestRejected(CleanupError):
    """The server answered a request with an error."""


@dataclass(frozen=True)
class ThreadRecord:
    id: UUID
    parent_id: UUID | None
    source: str  # "exec" or "subAgent"
    archived: bool
    updated_at: int | None  # Unix seconds, None when unusable
    status: str  # one of STATUSES, or "unknown"
    ephemeral: bool | None


def _uuid(value: object) -> UUID:
    try:
        if isinstance(value, str) and str(parsed := UUID(value)) == value:
            return parsed
    except ValueError:
        pass
    raise CleanupError(Reason.UNRECOGNIZED)


class Client:
    """Send one request at a time and keep the thread/deleted notifications."""

    def __init__(
        self,
        stdout: asyncio.StreamReader,
        stdin: asyncio.StreamWriter,
        *,
        request_timeout: float = 10,
    ):
        self._stdout = stdout
        self._stdin = stdin
        self._timeout = request_timeout
        self._buffer = bytearray()
        self._last_id = 0
        self.deleted: set[UUID] = set()

    async def initialize(self) -> dict[str, Any]:
        result = await self.request(
            "initialize",
            {
                "clientInfo": {"name": "drydock-agents", "version": "1"},
                "capabilities": {"experimentalApi": True},
            },
        )
        await self._send({"method": "initialized", "params": {}})
        return result

    async def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self._last_id += 1
        try:
            async with asyncio.timeout(self._timeout):
                await self._send(
                    {"id": self._last_id, "method": method, "params": params}
                )
                reply = await self._reply()
        except TimeoutError as exc:
            raise CleanupError(Reason.TIMEOUT) from exc
        if "error" in reply:
            raise RequestRejected(Reason.SCAN_FAILED)
        result = reply.get("result")
        if not isinstance(result, dict):
            raise CleanupError(Reason.UNRECOGNIZED)
        return result

    async def _send(self, message: dict[str, Any]) -> None:
        try:
            self._stdin.write(json.dumps(message).encode() + b"\n")
            await self._stdin.drain()
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise CleanupError(Reason.SCAN_INCOMPLETE) from exc

    async def _reply(self) -> dict[str, Any]:
        while True:
            try:
                message = json.loads(await self._frame())
            except (ValueError, RecursionError) as exc:
                raise CleanupError(Reason.UNRECOGNIZED) from exc
            if not isinstance(message, dict):
                raise CleanupError(Reason.UNRECOGNIZED)
            if "method" not in message:
                reply_id = message.get("id")
                if type(reply_id) is not int or reply_id != self._last_id:
                    raise CleanupError(Reason.UNRECOGNIZED)
                return message
            if "id" in message:
                # The server asks for a decision that cleanup must not make.
                raise CleanupError(Reason.UNRECOGNIZED)
            if message["method"] == "thread/deleted":
                params = message.get("params")
                self.deleted.add(
                    _uuid(params.get("threadId") if isinstance(params, dict) else None)
                )

    async def _frame(self) -> bytes:
        # One page may exceed the StreamReader line limit, so split lines here.
        searched = 0
        while (end := self._buffer.find(b"\n", searched)) < 0:
            searched = len(self._buffer)
            if searched > MAX_FRAME_BYTES:
                raise CleanupError(Reason.UNRECOGNIZED)
            chunk = await self._stdout.read(READ_SIZE)
            if not chunk:
                raise CleanupError(Reason.SCAN_INCOMPLETE)
            self._buffer += chunk
        if end > MAX_FRAME_BYTES:
            raise CleanupError(Reason.UNRECOGNIZED)
        frame = bytes(self._buffer[:end])
        del self._buffer[: end + 1]
        return frame


def _record(raw: object, *, archived: bool) -> ThreadRecord:
    if not isinstance(raw, dict):
        raise CleanupError(Reason.UNRECOGNIZED)
    parents = {raw.get("parentThreadId")} if raw.get("parentThreadId") else set()
    source = raw.get("source")
    if isinstance(source, dict) and source.keys() == {"subAgent"}:
        detail = source["subAgent"]
        spawn = detail.get("thread_spawn") if isinstance(detail, dict) else None
        if spawn is not None:
            # parentThreadId is often null. This edge is then the only evidence.
            if not isinstance(spawn, dict):
                raise CleanupError(Reason.UNRECOGNIZED)
            if spawn.get("parent_thread_id"):
                parents.add(spawn["parent_thread_id"])
        source = "subAgent"
    elif source != "exec":
        raise CleanupError(Reason.UNRECOGNIZED)
    parent_ids = {_uuid(parent) for parent in parents}
    if len(parent_ids) > 1:
        raise CleanupError(Reason.CONFLICT)
    updated_at = raw.get("updatedAt")
    status = raw.get("status")
    kind = status.get("type") if isinstance(status, dict) else None
    ephemeral = raw.get("ephemeral")
    return ThreadRecord(
        id=_uuid(raw.get("id")),
        parent_id=next(iter(parent_ids), None),
        source=source,
        archived=archived,
        updated_at=updated_at if type(updated_at) is int and updated_at > 0 else None,
        status=kind if isinstance(kind, str) and kind in STATUSES else "unknown",
        ephemeral=ephemeral if isinstance(ephemeral, bool) else None,
    )


async def list_threads(client: Client) -> tuple[ThreadRecord, ...]:
    """Return every worker thread, or raise when any page is missing."""
    records: dict[ThreadRecord, None] = {}
    for archived in (False, True):
        cursor: str | None = None
        seen: set[str] = set()
        while True:
            page = await client.request(
                "thread/list",
                {
                    "archived": archived,
                    "cursor": cursor,
                    "limit": PAGE_SIZE,
                    "modelProviders": [],  # every provider
                    "sourceKinds": list(SOURCE_KINDS),
                },
            )
            data = page.get("data")
            if not isinstance(data, list):
                raise CleanupError(Reason.UNRECOGNIZED)
            records.update(
                dict.fromkeys(_record(item, archived=archived) for item in data)
            )
            cursor = page.get("nextCursor")
            if cursor is None or cursor == "":
                break
            if not isinstance(cursor, str):
                raise CleanupError(Reason.UNRECOGNIZED)
            if cursor in seen:
                raise CleanupError(Reason.SCAN_INCOMPLETE)
            seen.add(cursor)
    return tuple(records)


def build_groups(
    records: Iterable[ThreadRecord],
) -> dict[UUID, tuple[ThreadRecord, ...]]:
    """Map each exec root to its whole tree, sorted by ID and not filtered by age.

    Deleting a root also deletes its descendants. An edge that cannot be placed
    could belong to any tree, so it rejects the whole listing.
    """
    by_id: dict[UUID, ThreadRecord] = {}
    for record in records:
        if by_id.setdefault(record.id, record) != record:
            raise CleanupError(Reason.CHANGED)
    children: defaultdict[UUID, list[ThreadRecord]] = defaultdict(list)
    roots = []
    for record in by_id.values():
        if (record.source == "exec") != (record.parent_id is None):
            raise CleanupError(Reason.CONFLICT)
        if record.parent_id is None:
            roots.append(record)
        elif record.parent_id in by_id:
            children[record.parent_id].append(record)
        else:
            raise CleanupError(Reason.SCAN_INCOMPLETE)
    groups = {}
    for root in roots:
        tree = [root]
        for record in tree:  # grows while descendants are found
            tree.extend(children[record.id])
        groups[root.id] = tuple(sorted(tree, key=lambda record: record.id))
    # Each record has one parent, so only a cycle is unreachable from a root.
    if sum(map(len, groups.values())) != len(by_id):
        raise CleanupError(Reason.CONFLICT)
    return groups
