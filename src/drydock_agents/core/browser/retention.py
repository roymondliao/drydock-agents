"""Private on-disk storage, v1 control formats, and non-blocking locks for browser retention."""

from __future__ import annotations

import asyncio
import errno
import fcntl
import json
import logging
import math
import os
import re
import stat
import threading
import time
from collections.abc import Callable, Generator, Mapping
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Protocol, TypeGuard
from uuid import uuid4

from drydock_agents.core.browser.files import (
    DIRECTORY,
    READ_FILE,
    mount_identity,
    open_directory,
)
from drydock_agents.core.execution import _await_cleanup

SCHEMA_VERSION = 1
SCAN_INTERVAL_SECONDS = 7 * 24 * 60 * 60
RETENTION_PERIOD_SECONDS = 14 * 24 * 60 * 60
SCAN_BATCH_SIZE = 32
SCAN_BUDGET_SECONDS = 5.0

_DIAGNOSTIC_LOGGER = logging.getLogger("drydock_agents.core.browser.retention")
_DIAGNOSTIC_LOGGER.propagate = False

MAINTENANCE_DIR_NAME = ".retention"
SCAN_LOCK_NAME = "scan.lock"
SCAN_STATE_NAME = "scan.json"
DELETING_DIR_NAME = "deleting"
LAST_ERROR_NAME = "last-error.json"
RESULTS_DIR_NAME = "results"
ROUND_DIR_PREFIX = "drydock-browser-"
CHANNEL_DIR_PREFIX = "channel-"
ROUND_STATE_NAME = "round.json"
ROUND_LOCK_NAME = "round.lock"
ATTEMPT_DIR_PREFIX = "attempt-"
PROCESS_STATE_NAME = "process.json"

_MAX_CONTROL_FILE_BYTES = 16384
_PRIVATE_DIR_MODE = 0o700
_PRIVATE_FILE_MODE = 0o600

_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_OPEN_DIR_FLAGS = DIRECTORY | _O_CLOEXEC
_OPEN_READ_FILE_FLAGS = READ_FILE | _O_CLOEXEC

_ROUND_ID_RE = re.compile(r"[0-9a-f]{32}", re.ASCII)
_ATTEMPT_DIR_RE = re.compile(r"attempt-([1-9][0-9]*)", re.ASCII)

ProcessStateValue = Literal["starting", "running", "stopped"]
_VALID_PROCESS_STATES = frozenset({"starting", "running", "stopped"})
_SCAN_STATE_KEYS = frozenset({"version", "last_scan_finished_at"})
_ROUND_STATE_KEYS = frozenset(
    {"version", "round_id", "finished_at", "abandoned_observed_at"}
)
_PROCESS_STATE_KEYS = frozenset({"version", "state", "pgid"})
_LAST_ERROR_KEYS = frozenset({"version", "recorded_at", "item", "errno"})


def is_valid_round_id(value: object) -> TypeGuard[str]:
    """Return True if value is a 32-character lowercase hexadecimal UUID."""
    return isinstance(value, str) and _ROUND_ID_RE.fullmatch(value) is not None


def round_dir_name(round_id: str) -> str:
    if not is_valid_round_id(round_id):
        raise ValueError(f"Invalid browser round id: {round_id!r}")
    return f"{ROUND_DIR_PREFIX}{round_id}"


def parse_round_dir_name(name: str) -> str | None:
    if not isinstance(name, str) or not name.startswith(ROUND_DIR_PREFIX):
        return None
    suffix = name.removeprefix(ROUND_DIR_PREFIX)
    return suffix if is_valid_round_id(suffix) else None


def channel_dir_name(round_id: str) -> str:
    if not is_valid_round_id(round_id):
        raise ValueError(f"Invalid browser round id: {round_id!r}")
    return f"{CHANNEL_DIR_PREFIX}{round_id}"


def parse_channel_dir_name(name: str) -> str | None:
    if not isinstance(name, str) or not name.startswith(CHANNEL_DIR_PREFIX):
        return None
    suffix = name.removeprefix(CHANNEL_DIR_PREFIX)
    return suffix if is_valid_round_id(suffix) else None


def attempt_dir_name(number: int) -> str:
    if type(number) is not int or number < 1:
        raise ValueError(f"Attempt number must be a positive integer: {number!r}")
    return f"{ATTEMPT_DIR_PREFIX}{number}"


def parse_attempt_dir_name(name: str) -> int | None:
    if not isinstance(name, str):
        return None
    match = _ATTEMPT_DIR_RE.fullmatch(name)
    if match is None:
        return None
    return int(match.group(1))


def _validate_utc_seconds(value: object, *, field: str = "timestamp") -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{field} must be a non-negative integer UTC Unix timestamp")
    return value


def utc_now_seconds(now: datetime | None = None) -> int:
    """Convert an aware datetime (or current UTC time) to UTC Unix seconds integer."""
    if now is None:
        return int(datetime.now(UTC).timestamp())
    if not isinstance(now, datetime):
        raise ValueError("now must be a timezone-aware datetime")
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("datetime must be timezone-aware")
    seconds = int(now.astimezone(UTC).timestamp())
    return _validate_utc_seconds(seconds, field="now")


def _to_utc_seconds(
    value: int | datetime | None = None, *, field: str = "timestamp"
) -> int:
    if value is None:
        return utc_now_seconds()
    if isinstance(value, datetime):
        return utc_now_seconds(value)
    return _validate_utc_seconds(value, field=field)


def from_utc_seconds(timestamp: int) -> datetime:
    """Convert a UTC Unix seconds integer to a UTC-aware datetime."""
    seconds = _validate_utc_seconds(timestamp, field="timestamp")
    return datetime.fromtimestamp(seconds, tz=UTC)


def _validate_relative_item(item: object) -> str:
    if not isinstance(item, str) or not item:
        raise ValueError("item must be a non-empty relative path string")
    if any(ch in item for ch in ("\0", "\r", "\n")):
        raise ValueError("item must not contain control characters")
    if item.startswith("/") or "\\" in item:
        raise ValueError("item must be a relative POSIX path")
    parts = item.split("/")
    if any(part == ".." or part == "" for part in parts):
        raise ValueError("item must not contain empty or parent path segments")
    return item


def _validate_entry_name(name: str) -> str:
    if not isinstance(name, str) or not name or name in (".", ".."):
        raise ValueError(f"Expected a single relative entry name: {name!r}")
    if (
        "/" in name
        or "\0" in name
        or os.sep in name
        or (os.altsep is not None and os.altsep in name)
    ):
        raise ValueError(f"Expected a single relative entry name: {name!r}")
    return name


def _is_valid_version(value: object) -> bool:
    return type(value) is int and value == SCHEMA_VERSION


@dataclass(frozen=True, slots=True)
class ScanState:
    """Versioned scan completion timestamp stored in .retention/scan.json."""

    last_scan_finished_at: int
    version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not _is_valid_version(self.version):
            raise ValueError(f"Unsupported scan state version: {self.version!r}")
        _validate_utc_seconds(self.last_scan_finished_at, field="last_scan_finished_at")

    def to_dict(self) -> dict[str, object]:
        return {
            "version": self.version,
            "last_scan_finished_at": self.last_scan_finished_at,
        }


@dataclass(frozen=True, slots=True)
class RoundState:
    """Versioned browser round marker stored in results/drydock-browser-<uuid>/round.json."""

    round_id: str
    finished_at: int | None = None
    abandoned_observed_at: int | None = None
    version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not _is_valid_version(self.version):
            raise ValueError(f"Unsupported round state version: {self.version!r}")
        if not is_valid_round_id(self.round_id):
            raise ValueError(f"Invalid round_id: {self.round_id!r}")
        if self.finished_at is not None:
            _validate_utc_seconds(self.finished_at, field="finished_at")
        if self.abandoned_observed_at is not None:
            _validate_utc_seconds(
                self.abandoned_observed_at, field="abandoned_observed_at"
            )
        if self.finished_at is not None and self.abandoned_observed_at is not None:
            raise ValueError(
                "Round state cannot set both finished_at and abandoned_observed_at"
            )

    @property
    def effective_ended_at(self) -> int | None:
        if self.finished_at is not None:
            return self.finished_at
        return self.abandoned_observed_at

    def to_dict(self) -> dict[str, object]:
        return {
            "version": self.version,
            "round_id": self.round_id,
            "finished_at": self.finished_at,
            "abandoned_observed_at": self.abandoned_observed_at,
        }


@dataclass(frozen=True, slots=True)
class ProcessState:
    """Versioned per-attempt process group state stored in attempt-N/process.json."""

    state: ProcessStateValue
    pgid: int | None = None
    version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not _is_valid_version(self.version):
            raise ValueError(f"Unsupported process state version: {self.version!r}")
        if self.state not in _VALID_PROCESS_STATES:
            raise ValueError(f"Invalid process state: {self.state!r}")
        if self.state == "running":
            if type(self.pgid) is not int or self.pgid <= 0:
                raise ValueError(
                    "Running process state requires a positive integer pgid"
                )
        elif self.pgid is not None:
            raise ValueError(f"Process state {self.state!r} must have pgid=None")

    def to_dict(self) -> dict[str, object]:
        return {
            "version": self.version,
            "state": self.state,
            "pgid": self.pgid,
        }


@dataclass(frozen=True, slots=True)
class LastErrorRecord:
    """Local diagnostic record stored in .retention/last-error.json."""

    recorded_at: int
    item: str
    errno: int | None = None
    version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not _is_valid_version(self.version):
            raise ValueError(f"Unsupported last-error version: {self.version!r}")
        _validate_utc_seconds(self.recorded_at, field="recorded_at")
        _validate_relative_item(self.item)
        if self.errno is not None and (type(self.errno) is not int or self.errno <= 0):
            raise ValueError("errno must be None or a positive integer")

    def to_dict(self) -> dict[str, object]:
        return {
            "version": self.version,
            "recorded_at": self.recorded_at,
            "item": self.item,
            "errno": self.errno,
        }


def _parse_scan_state(data: object) -> ScanState | None:
    if not isinstance(data, Mapping) or data.keys() != _SCAN_STATE_KEYS:
        return None
    try:
        return ScanState(
            version=data["version"],  # type: ignore[arg-type]
            last_scan_finished_at=data["last_scan_finished_at"],  # type: ignore[arg-type]
        )
    except ValueError:
        return None


def _parse_round_state(
    data: object, *, expected_round_id: str | None = None
) -> RoundState | None:
    if expected_round_id is not None and not is_valid_round_id(expected_round_id):
        return None
    if not isinstance(data, Mapping) or data.keys() != _ROUND_STATE_KEYS:
        return None
    try:
        state = RoundState(
            version=data["version"],  # type: ignore[arg-type]
            round_id=data["round_id"],  # type: ignore[arg-type]
            finished_at=data["finished_at"],  # type: ignore[arg-type]
            abandoned_observed_at=data["abandoned_observed_at"],  # type: ignore[arg-type]
        )
    except ValueError:
        return None
    if expected_round_id is not None and state.round_id != expected_round_id:
        return None
    return state


def _parse_process_state(data: object) -> ProcessState | None:
    if not isinstance(data, Mapping) or data.keys() != _PROCESS_STATE_KEYS:
        return None
    try:
        return ProcessState(
            version=data["version"],  # type: ignore[arg-type]
            state=data["state"],  # type: ignore[arg-type]
            pgid=data["pgid"],  # type: ignore[arg-type]
        )
    except ValueError:
        return None


def _parse_last_error(data: object) -> LastErrorRecord | None:
    if not isinstance(data, Mapping) or data.keys() != _LAST_ERROR_KEYS:
        return None
    try:
        return LastErrorRecord(
            version=data["version"],  # type: ignore[arg-type]
            recorded_at=data["recorded_at"],  # type: ignore[arg-type]
            item=data["item"],  # type: ignore[arg-type]
            errno=data["errno"],  # type: ignore[arg-type]
        )
    except ValueError:
        return None


def _require_private_dir_stat(info: os.stat_result) -> None:
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or (info.st_mode & 0o077) != 0
        or (info.st_mode & 0o700) != _PRIVATE_DIR_MODE
    ):
        raise OSError(
            errno.EACCES, "Expected an accessible owner-only directory (0700)"
        )


def _require_owned_dir_stat(info: os.stat_result) -> None:
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise OSError(errno.EACCES, "Expected an owner-owned directory")


def _require_private_file_stat(info: os.stat_result) -> None:
    if stat.S_ISLNK(info.st_mode):
        raise OSError(errno.ELOOP, "Refusing symlink where a regular file is expected")
    if stat.S_ISDIR(info.st_mode):
        raise OSError(errno.EISDIR, "Expected a regular file, found directory")
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != _PRIVATE_FILE_MODE
        or info.st_nlink != 1
    ):
        raise OSError(
            errno.EACCES,
            "Expected a single-link owner-only regular file with mode 0600",
        )


def _require_same_mount(parent_fd: int, child_fd: int) -> None:
    if mount_identity(child_fd) != mount_identity(parent_fd):
        raise OSError(errno.EXDEV, "Entry crosses filesystem mount boundary")


def _ensure_non_inheritable(fd: int) -> None:
    if os.get_inheritable(fd):
        os.set_inheritable(fd, False)


@contextmanager
def closing_fd(fd: int) -> Generator[int]:
    """Close an open OS file descriptor on exit."""
    try:
        yield fd
    finally:
        os.close(fd)


def open_browser_root(root: Path) -> int:
    """Open a verified, owner-only browser root directory without following symlinks."""
    fd: int | None = open_directory(root)
    try:
        _ensure_non_inheritable(fd)
        _require_private_dir_stat(os.fstat(fd))
        result = fd
        fd = None
        return result
    finally:
        if fd is not None:
            os.close(fd)


def open_private_dir(
    parent_fd: int,
    name: str,
    *,
    create: bool = False,
    require_same_mount: bool = True,
) -> int:
    """Open (or create) an owner-only 0700 child directory relative to parent_fd."""
    entry = _validate_entry_name(name)
    if create:
        try:
            os.mkdir(entry, _PRIVATE_DIR_MODE, dir_fd=parent_fd)
        except FileExistsError:
            pass
    fd: int | None = os.open(entry, _OPEN_DIR_FLAGS, dir_fd=parent_fd)
    try:
        _ensure_non_inheritable(fd)
        _require_private_dir_stat(os.fstat(fd))
        if require_same_mount:
            _require_same_mount(parent_fd, fd)
        result = fd
        fd = None
        return result
    finally:
        if fd is not None:
            os.close(fd)


def open_existing_dir(
    parent_fd: int,
    name: str,
    *,
    require_same_mount: bool = True,
) -> int:
    """Open an existing owner-owned child directory relative to parent_fd without following symlinks."""
    entry = _validate_entry_name(name)
    fd: int | None = os.open(entry, _OPEN_DIR_FLAGS, dir_fd=parent_fd)
    try:
        _ensure_non_inheritable(fd)
        _require_owned_dir_stat(os.fstat(fd))
        if require_same_mount:
            _require_same_mount(parent_fd, fd)
        result = fd
        fd = None
        return result
    finally:
        if fd is not None:
            os.close(fd)


def verify_same_entry(parent_fd: int, name: str, fd: int) -> bool:
    """Return True if parent_fd/name currently refers to the same inode, device, and type as fd."""
    entry = _validate_entry_name(name)
    try:
        link_info = os.lstat(entry, dir_fd=parent_fd)
    except FileNotFoundError:
        return False
    open_info = os.fstat(fd)
    return (
        link_info.st_ino == open_info.st_ino
        and link_info.st_dev == open_info.st_dev
        and stat.S_IFMT(link_info.st_mode) == stat.S_IFMT(open_info.st_mode)
    )


class FileLock:
    """Non-inheritable, fixed-inode non-blocking exclusive flock handle."""

    def __init__(self, fd: int, *, ino: int, dev: int) -> None:
        self._fd: int | None = fd
        self._ino = ino
        self._dev = dev

    @property
    def fd(self) -> int:
        if self._fd is None:
            raise ValueError("Lock has already been released")
        return self._fd

    @property
    def closed(self) -> bool:
        return self._fd is None

    @property
    def ino(self) -> int:
        return self._ino

    @property
    def dev(self) -> int:
        return self._dev

    def release(self) -> None:
        fd = self._fd
        if fd is None:
            return
        self._fd = None
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        finally:
            os.close(fd)

    def __enter__(self) -> FileLock:
        if self._fd is None:
            raise ValueError("Cannot enter a released lock")
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.release()


def _acquire_lock(
    dir_fd: int,
    name: str,
    *,
    create: bool = False,
    exclusive_create: bool = False,
) -> FileLock | None:
    """Acquire a non-blocking exclusive flock on a fixed-inode 0600 file.

    Returns None when the lock is currently held by another open file description.
    Raises FileNotFoundError when create=False and the lock file does not exist.
    Raises OSError (including ELOOP for symlinks) on filesystem boundary violations.
    Never unlinks lock files by name.
    """
    entry = _validate_entry_name(name)
    if exclusive_create and not create:
        raise ValueError("exclusive_create requires create=True")

    created = False
    fd: int | None
    if create:
        create_flags = (
            os.O_RDWR
            | os.O_CREAT
            | os.O_EXCL
            | os.O_NOFOLLOW
            | os.O_NONBLOCK
            | _O_CLOEXEC
        )
        try:
            fd = os.open(entry, create_flags, _PRIVATE_FILE_MODE, dir_fd=dir_fd)
            created = True
        except FileExistsError:
            if exclusive_create:
                try:
                    existing = os.lstat(entry, dir_fd=dir_fd)
                except FileNotFoundError:
                    existing = None
                if existing is not None and stat.S_ISLNK(existing.st_mode):
                    raise OSError(
                        errno.ELOOP, "Refusing to follow symlink lock file", entry
                    ) from None
                raise
            fd = os.open(
                entry,
                os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | _O_CLOEXEC,
                dir_fd=dir_fd,
            )
    else:
        fd = os.open(entry, _OPEN_READ_FILE_FLAGS, dir_fd=dir_fd)

    locked = False
    try:
        _ensure_non_inheritable(fd)
        if created:
            os.fchmod(fd, _PRIVATE_FILE_MODE)
        info = os.fstat(fd)
        _require_private_file_stat(info)
        _require_same_mount(dir_fd, fd)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                return None
            raise
        locked = True
        if not verify_same_entry(dir_fd, entry, fd):
            raise OSError(errno.ESTALE, "Lock file changed during acquisition", entry)
        result = FileLock(fd, ino=info.st_ino, dev=info.st_dev)
        fd = None
        locked = False
        return result
    finally:
        if fd is not None:
            if locked:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
            os.close(fd)


def acquire_scan_lock(retention_fd: int) -> FileLock | None:
    """Acquire the shared non-blocking scan lock inside .retention/."""
    return _acquire_lock(retention_fd, SCAN_LOCK_NAME, create=True)


def acquire_round_lock(round_fd: int) -> FileLock | None:
    """Acquire an existing per-round non-blocking flock without creating a lock file."""
    return _acquire_lock(round_fd, ROUND_LOCK_NAME, create=False)


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    written = 0
    while written < len(view):
        written += os.write(fd, view[written:])


def _read_bounded(fd: int, limit: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = os.read(fd, min(4096, limit + 1 - total))
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
        if total > limit:
            raise ValueError("Control file exceeds size limit")
    return b"".join(chunks)


def _fsync_dir(dir_fd: int) -> None:
    try:
        os.fsync(dir_fd)
    except OSError as exc:
        if exc.errno not in (errno.EINVAL, errno.EBADF, errno.EROFS):
            raise


def _unlink_if_same_inode(
    dir_fd: int, name: str, expected: os.stat_result | None
) -> None:
    if expected is None:
        return
    try:
        current = os.lstat(name, dir_fd=dir_fd)
        if (
            current.st_ino == expected.st_ino
            and current.st_dev == expected.st_dev
            and stat.S_ISREG(current.st_mode)
        ):
            os.unlink(name, dir_fd=dir_fd)
    except OSError:
        pass


def _no_duplicate_object_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _atomic_write_json(dir_fd: int, name: str, payload: Mapping[str, object]) -> None:
    """Write a 0600 JSON control file via a same-directory private temp file and os.replace."""
    entry = _validate_entry_name(name)
    try:
        existing = os.lstat(entry, dir_fd=dir_fd)
    except FileNotFoundError:
        existing = None
    if existing is not None:
        _require_private_file_stat(existing)
        if existing.st_dev != os.fstat(dir_fd).st_dev:
            raise OSError(
                errno.EXDEV, "Control file crosses filesystem mount boundary", entry
            )

    raw = (
        json.dumps(dict(payload), ensure_ascii=False, separators=(",", ":")) + "\n"
    ).encode("utf-8")
    if len(raw) > _MAX_CONTROL_FILE_BYTES:
        raise ValueError("Serialized control file exceeds size limit")

    temp_name = f".{entry}.tmp-{uuid4().hex}"
    temp_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | _O_CLOEXEC
    fd: int | None = os.open(temp_name, temp_flags, _PRIVATE_FILE_MODE, dir_fd=dir_fd)
    temp_info: os.stat_result | None = None
    replaced = False
    try:
        try:
            _ensure_non_inheritable(fd)
            os.fchmod(fd, _PRIVATE_FILE_MODE)
            temp_info = os.fstat(fd)
            _write_all(fd, raw)
            os.fsync(fd)
        finally:
            close_fd = fd
            fd = None
            os.close(close_fd)
        os.replace(temp_name, entry, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        replaced = True
    finally:
        if not replaced:
            _unlink_if_same_inode(dir_fd, temp_name, temp_info)
    _fsync_dir(dir_fd)


def _read_control_json(dir_fd: int, name: str) -> dict[str, object] | None:
    """Read and strictly decode a 0600 JSON control file relative to dir_fd.

    Returns None when the file is missing, oversized, or contains malformed JSON.
    Raises OSError (including ELOOP for symlinks) on filesystem boundary violations.
    """
    entry = _validate_entry_name(name)
    try:
        fd = os.open(entry, _OPEN_READ_FILE_FLAGS, dir_fd=dir_fd)
    except FileNotFoundError:
        return None
    try:
        _ensure_non_inheritable(fd)
        info = os.fstat(fd)
        _require_private_file_stat(info)
        _require_same_mount(dir_fd, fd)
        if info.st_size > _MAX_CONTROL_FILE_BYTES:
            return None
        try:
            raw = _read_bounded(fd, _MAX_CONTROL_FILE_BYTES)
        except ValueError:
            return None
    finally:
        os.close(fd)

    try:
        decoded = json.loads(
            raw.decode("utf-8"), object_pairs_hook=_no_duplicate_object_pairs
        )
    except UnicodeDecodeError, ValueError, RecursionError:
        return None
    return decoded if isinstance(decoded, dict) else None


def read_scan_state(retention_fd: int) -> ScanState | None:
    data = _read_control_json(retention_fd, SCAN_STATE_NAME)
    if data is None:
        return None
    return _parse_scan_state(data)


def write_scan_state(retention_fd: int, state: ScanState) -> None:
    if not isinstance(state, ScanState):
        raise TypeError("Expected ScanState")
    _atomic_write_json(retention_fd, SCAN_STATE_NAME, state.to_dict())


def read_round_state(
    round_fd: int, *, expected_round_id: str | None = None
) -> RoundState | None:
    data = _read_control_json(round_fd, ROUND_STATE_NAME)
    if data is None:
        return None
    return _parse_round_state(data, expected_round_id=expected_round_id)


def write_round_state(round_fd: int, state: RoundState) -> None:
    if not isinstance(state, RoundState):
        raise TypeError("Expected RoundState")
    _atomic_write_json(round_fd, ROUND_STATE_NAME, state.to_dict())


def read_process_state(attempt_fd: int) -> ProcessState | None:
    data = _read_control_json(attempt_fd, PROCESS_STATE_NAME)
    if data is None:
        return None
    return _parse_process_state(data)


def write_process_state(attempt_fd: int, state: ProcessState) -> None:
    if not isinstance(state, ProcessState):
        raise TypeError("Expected ProcessState")
    _atomic_write_json(attempt_fd, PROCESS_STATE_NAME, state.to_dict())


def read_last_error(retention_fd: int) -> LastErrorRecord | None:
    data = _read_control_json(retention_fd, LAST_ERROR_NAME)
    if data is None:
        return None
    return _parse_last_error(data)


def write_last_error(retention_fd: int, record: LastErrorRecord) -> None:
    if not isinstance(record, LastErrorRecord):
        raise TypeError("Expected LastErrorRecord")
    _atomic_write_json(retention_fd, LAST_ERROR_NAME, record.to_dict())


class RoundHandle:
    """Owned handle holding a verified round directory fd and its exclusive round lock."""

    def __init__(
        self,
        *,
        round_id: str,
        round_fd: int,
        lock: FileLock,
        state: RoundState,
    ) -> None:
        self._round_id = round_id
        self._round_fd: int | None = round_fd
        self._lock = lock
        self._state: RoundState | None = state

    @property
    def round_id(self) -> str:
        return self._round_id

    @property
    def round_fd(self) -> int:
        if self._round_fd is None:
            raise ValueError("Round handle has already been released")
        return self._round_fd

    @property
    def lock(self) -> FileLock:
        return self._lock

    @property
    def state(self) -> RoundState | None:
        return self._state

    @property
    def closed(self) -> bool:
        return self._round_fd is None and self._lock.closed

    def reload_state(self) -> RoundState | None:
        fd = self.round_fd
        try:
            state = read_round_state(fd, expected_round_id=self._round_id)
        except BaseException:
            self._state = None
            raise
        self._state = state
        return state

    def mark_finished(self, finished_at: int | datetime | None = None) -> RoundState:
        fd = self.round_fd
        if self._state is None:
            raise ValueError("Cannot mark finished without a valid round state")
        if self._state.abandoned_observed_at is not None:
            raise ValueError(
                "Cannot mark finished_at when abandoned_observed_at is already set"
            )
        if self._state.finished_at is not None:
            return self._state
        state = RoundState(
            round_id=self._round_id,
            finished_at=_to_utc_seconds(finished_at, field="finished_at"),
            abandoned_observed_at=None,
        )
        write_round_state(fd, state)
        self._state = state
        return state

    def mark_abandoned_observed(
        self, observed_at: int | datetime | None = None
    ) -> RoundState:
        fd = self.round_fd
        if self._state is None:
            raise ValueError(
                "Cannot mark abandoned_observed_at without a valid round state"
            )
        if self._state.finished_at is not None:
            raise ValueError(
                "Cannot mark abandoned_observed_at when finished_at is already set"
            )
        if self._state.abandoned_observed_at is not None:
            return self._state
        state = RoundState(
            round_id=self._round_id,
            finished_at=None,
            abandoned_observed_at=_to_utc_seconds(
                observed_at, field="abandoned_observed_at"
            ),
        )
        write_round_state(fd, state)
        self._state = state
        return state

    def _open_attempt_dir(self, number: int, *, create: bool = False) -> int:
        name = attempt_dir_name(number)
        if create:
            return open_private_dir(self.round_fd, name, create=True)
        return open_existing_dir(self.round_fd, name)

    def write_attempt_state(
        self, number: int, state: ProcessState, *, create_dir: bool = False
    ) -> None:
        with closing_fd(
            self._open_attempt_dir(number, create=create_dir)
        ) as attempt_fd:
            write_process_state(attempt_fd, state)

    def read_attempt_state(self, number: int) -> ProcessState | None:
        try:
            attempt_fd = self._open_attempt_dir(number, create=False)
        except FileNotFoundError:
            return None
        with closing_fd(attempt_fd):
            return read_process_state(attempt_fd)

    def release(self) -> None:
        fd = self._round_fd
        self._round_fd = None
        try:
            self._lock.release()
        finally:
            if fd is not None:
                os.close(fd)

    def __enter__(self) -> RoundHandle:
        if self._round_fd is None or self._lock.closed:
            raise ValueError("Cannot enter a released round handle")
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.release()


def publish_round(results_fd: int, round_id: str) -> RoundHandle:
    """Create and publish a new v1 browser round: exclusive mkdir -> lock -> round.json.

    Refuses to take over an existing directory (raises FileExistsError). The round
    only becomes visible as a v1 scan candidate after round.lock is held and
    round.json is atomically replaced into place.
    """
    dir_name = round_dir_name(round_id)
    os.mkdir(dir_name, _PRIVATE_DIR_MODE, dir_fd=results_fd)
    round_fd: int | None = open_private_dir(results_fd, dir_name, create=False)
    lock: FileLock | None = None
    try:
        lock = _acquire_lock(
            round_fd, ROUND_LOCK_NAME, create=True, exclusive_create=True
        )
        if lock is None:
            raise OSError(errno.EAGAIN, "Round lock is already held", dir_name)
        if not verify_same_entry(results_fd, dir_name, round_fd):
            raise OSError(
                errno.ESTALE, "Round directory changed during publication", dir_name
            )
        initial_state = RoundState(
            round_id=round_id, finished_at=None, abandoned_observed_at=None
        )
        write_round_state(round_fd, initial_state)
        handle = RoundHandle(
            round_id=round_id, round_fd=round_fd, lock=lock, state=initial_state
        )
        round_fd = None
        lock = None
        return handle
    finally:
        try:
            if lock is not None:
                lock.release()
        finally:
            if round_fd is not None:
                os.close(round_fd)


def open_locked_round(results_fd: int, name: str) -> RoundHandle | None:
    """Open an existing v1 round directory, acquire its existing lock, and verify round.json.

    Never creates round.lock for unmarked directories. Skips (returns None) when the
    entry is not a v1 round candidate, including symlinks, non-directories, invalid
    names, missing dir/lock/state, busy locks, corrupt or mismatched markers, or
    concurrently replaced directories. Raises OSError when a lock or control file
    inside a real round directory violates filesystem boundaries (e.g. symlink).
    """
    round_id = parse_round_dir_name(name)
    if round_id is None:
        return None
    try:
        round_fd: int | None = open_existing_dir(
            results_fd, name, require_same_mount=True
        )
    except OSError as exc:
        if exc.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP):
            return None
        raise

    lock: FileLock | None = None
    try:
        try:
            lock = acquire_round_lock(round_fd)
        except FileNotFoundError:
            return None
        if lock is None:
            return None
        if not verify_same_entry(results_fd, name, round_fd):
            return None
        state = read_round_state(round_fd, expected_round_id=round_id)
        if state is None:
            return None
        handle = RoundHandle(
            round_id=round_id, round_fd=round_fd, lock=lock, state=state
        )
        round_fd = None
        lock = None
        return handle
    finally:
        try:
            if lock is not None:
                lock.release()
        finally:
            if round_fd is not None:
                os.close(round_fd)


ScanOutcome = Literal[
    "completed",
    "not_due",
    "lock_busy",
    "stopped",
    "budget_exhausted",
    "traversal_error",
    "init_failed",
]


def is_scan_due(state: ScanState | None, now: int) -> bool:
    """Return True when a scan is due: missing/corrupt/future record or >= 7 days elapsed."""
    _validate_utc_seconds(now, field="now")
    if state is None:
        return True
    if state.last_scan_finished_at > now:
        return True
    return (now - state.last_scan_finished_at) >= SCAN_INTERVAL_SECONDS


def _default_group_is_absent(pgid: int) -> bool:
    """Return True only when os.killpg(pgid, 0) raises ESRCH (ProcessLookupError)."""
    if type(pgid) is not int or pgid <= 0:
        return False
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    return False


def _record_diagnostic(
    retention_fd: int | None, *, now: int, item: str, exc: OSError
) -> None:
    """Silently record the latest local retention error without console propagation."""
    err_no = exc.errno if type(exc.errno) is int and exc.errno > 0 else None
    try:
        rel_item = _validate_relative_item(item)
    except ValueError:
        rel_item = "."
    _DIAGNOSTIC_LOGGER.debug(
        "retention error item=%s errno=%s", rel_item, err_no, exc_info=False
    )
    if retention_fd is None:
        return
    try:
        write_last_error(
            retention_fd,
            LastErrorRecord(recorded_at=now, item=rel_item, errno=err_no),
        )
    except OSError, ValueError:
        pass


@dataclass(slots=True)
class _BatchBudget:
    remaining: int
    processed: int = 0

    def consume(self) -> None:
        self.remaining -= 1
        self.processed += 1


class _Scandir(Protocol):
    def __next__(self) -> os.DirEntry[str]: ...
    def close(self) -> None: ...


@dataclass(slots=True)
class _TreeFrame:
    parent_fd: int
    name: str
    rel_path: str
    fd: int | None
    ino: int
    dev: int
    mount: int
    scanner: _Scandir | None = None
    preserved: bool = False


class _SafeTreeDeleter:
    """Incremental, fd-relative directory tree remover with mount and symlink boundaries."""

    def __init__(
        self,
        parent_fd: int,
        name: str,
        rel_path: str,
        parent_mount: int,
        *,
        on_error: Callable[[str, OSError], None],
    ) -> None:
        self._parent_fd = parent_fd
        self._name = name
        self._rel_path = rel_path
        self._parent_mount = parent_mount
        self._on_error = on_error
        self._started = False
        self._stack: list[_TreeFrame] = []
        self.had_error = False

    def _start(self) -> None:
        self._started = True
        try:
            info = os.lstat(self._name, dir_fd=self._parent_fd)
        except FileNotFoundError:
            return
        except OSError as exc:
            self.had_error = True
            self._on_error(self._rel_path, exc)
            return

        if stat.S_ISLNK(info.st_mode):
            self.had_error = True
            self._on_error(
                self._rel_path,
                OSError(errno.ELOOP, "Refusing to traverse symlink directory"),
            )
            return
        if not stat.S_ISDIR(info.st_mode):
            self.had_error = True
            self._on_error(
                self._rel_path,
                OSError(errno.ENOTDIR, "Expected directory for removal"),
            )
            return

        fd: int | None = None
        try:
            fd = os.open(self._name, _OPEN_DIR_FLAGS, dir_fd=self._parent_fd)
            _ensure_non_inheritable(fd)
            if not verify_same_entry(self._parent_fd, self._name, fd):
                self.had_error = True
                self._on_error(
                    self._rel_path,
                    OSError(errno.ESTALE, "Directory changed during open"),
                )
                return
            if mount_identity(fd) != self._parent_mount:
                self.had_error = True
                self._on_error(
                    self._rel_path,
                    OSError(errno.EXDEV, "Directory crosses mount boundary"),
                )
                return
            open_info = os.fstat(fd)
            frame = _TreeFrame(
                parent_fd=self._parent_fd,
                name=self._name,
                rel_path=self._rel_path,
                fd=fd,
                ino=open_info.st_ino,
                dev=open_info.st_dev,
                mount=self._parent_mount,
            )
            fd = None
            self._stack.append(frame)
        except FileNotFoundError:
            return
        except OSError as exc:
            self.had_error = True
            self._on_error(self._rel_path, exc)
        finally:
            if fd is not None:
                os.close(fd)

    @staticmethod
    def _close_frame(frame: _TreeFrame) -> None:
        scanner = frame.scanner
        frame.scanner = None
        if scanner is not None:
            scanner.close()
        fd = frame.fd
        frame.fd = None
        if fd is not None:
            os.close(fd)

    def _finish_frame(self, frame: _TreeFrame) -> None:
        assert frame.fd is not None
        same_entry = verify_same_entry(frame.parent_fd, frame.name, frame.fd)
        self._close_frame(frame)
        self._stack.pop()
        preserved = frame.preserved
        if not preserved:
            if not same_entry:
                preserved = True
                self.had_error = True
                self._on_error(
                    frame.rel_path,
                    OSError(errno.ESTALE, "Directory changed before removal"),
                )
            else:
                try:
                    info = os.lstat(frame.name, dir_fd=frame.parent_fd)
                    if (
                        info.st_ino == frame.ino
                        and info.st_dev == frame.dev
                        and stat.S_ISDIR(info.st_mode)
                    ):
                        os.rmdir(frame.name, dir_fd=frame.parent_fd)
                    else:
                        preserved = True
                        self.had_error = True
                        self._on_error(
                            frame.rel_path,
                            OSError(errno.ESTALE, "Directory replaced before rmdir"),
                        )
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    preserved = True
                    self.had_error = True
                    self._on_error(frame.rel_path, exc)
        if preserved and self._stack:
            self._stack[-1].preserved = True

    def step(
        self, budget: _BatchBudget, should_stop: Callable[[], bool]
    ) -> Literal["done", "paused"]:
        if not self._started:
            if should_stop():
                return "paused"
            self._start()
        while self._stack and budget.remaining > 0:
            if should_stop():
                return "paused"
            frame = self._stack[-1]
            assert frame.fd is not None
            if frame.scanner is None:
                try:
                    frame.scanner = os.scandir(frame.fd)
                except OSError as exc:
                    frame.preserved = True
                    self.had_error = True
                    self._on_error(frame.rel_path, exc)
                    self._finish_frame(frame)
                    budget.consume()
                    continue

            try:
                entry = next(frame.scanner)
            except StopIteration:
                self._finish_frame(frame)
                budget.consume()
                continue
            except OSError as exc:
                frame.preserved = True
                self.had_error = True
                self._on_error(frame.rel_path, exc)
                self._finish_frame(frame)
                budget.consume()
                continue

            budget.consume()
            child_rel = f"{frame.rel_path}/{entry.name}"
            try:
                info = os.lstat(entry.name, dir_fd=frame.fd)
            except FileNotFoundError:
                continue
            except OSError as exc:
                frame.preserved = True
                self.had_error = True
                self._on_error(child_rel, exc)
                continue

            if stat.S_ISLNK(info.st_mode):
                # Inside a deletion tree, unlink symlinks without ever descending.
                try:
                    os.unlink(entry.name, dir_fd=frame.fd)
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    frame.preserved = True
                    self.had_error = True
                    self._on_error(child_rel, exc)
                continue

            if stat.S_ISDIR(info.st_mode):
                child_fd: int | None = None
                try:
                    child_fd = os.open(entry.name, _OPEN_DIR_FLAGS, dir_fd=frame.fd)
                    _ensure_non_inheritable(child_fd)
                    if not verify_same_entry(frame.fd, entry.name, child_fd):
                        frame.preserved = True
                        self.had_error = True
                        self._on_error(
                            child_rel,
                            OSError(
                                errno.ESTALE, "Child directory changed during open"
                            ),
                        )
                        continue
                    if mount_identity(child_fd) != frame.mount:
                        frame.preserved = True
                        self.had_error = True
                        self._on_error(
                            child_rel,
                            OSError(errno.EXDEV, "Child crosses mount boundary"),
                        )
                        continue
                    child_info = os.fstat(child_fd)
                    child_frame = _TreeFrame(
                        parent_fd=frame.fd,
                        name=entry.name,
                        rel_path=child_rel,
                        fd=child_fd,
                        ino=child_info.st_ino,
                        dev=child_info.st_dev,
                        mount=frame.mount,
                    )
                    child_fd = None
                    self._stack.append(child_frame)
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    frame.preserved = True
                    self.had_error = True
                    self._on_error(child_rel, exc)
                finally:
                    if child_fd is not None:
                        os.close(child_fd)
                continue

            try:
                os.unlink(entry.name, dir_fd=frame.fd)
            except FileNotFoundError:
                pass
            except OSError as exc:
                frame.preserved = True
                self.had_error = True
                self._on_error(child_rel, exc)

        return "done" if not self._stack else "paused"

    def close(self) -> None:
        while self._stack:
            self._close_frame(self._stack.pop())


class _RoundEvaluation:
    """Stateful, incremental per-UUID round evaluation shared by results and channel entries."""

    def __init__(self, session: RetentionScanSession, round_id: str) -> None:
        self._session = session
        self._round_id = round_id
        self._stage: Literal[
            "open",
            "check_attempts",
            "clean_channel",
            "check_expiry",
            "delete_moved",
            "done",
        ] = "open"
        self._handle: RoundHandle | None = None
        self._attempt_scanner: _Scandir | None = None
        self._deleter: _SafeTreeDeleter | None = None

    def _release_handle(self) -> None:
        scanner = self._attempt_scanner
        self._attempt_scanner = None
        if scanner is not None:
            scanner.close()
        handle = self._handle
        self._handle = None
        if handle is not None:
            handle.release()

    def _finish(self) -> None:
        deleter = self._deleter
        self._deleter = None
        if deleter is not None:
            deleter.close()
        self._release_handle()
        self._stage = "done"

    def step(
        self, budget: _BatchBudget, should_stop: Callable[[], bool]
    ) -> Literal["done", "paused"]:
        while self._stage != "done" and budget.remaining > 0:
            if should_stop():
                return "paused"

            if self._stage == "open":
                results_fd = self._session._get_results_fd()
                if results_fd is None:
                    self._finish()
                    return "done"
                r_name = round_dir_name(self._round_id)
                rel_round = f"{RESULTS_DIR_NAME}/{r_name}"
                try:
                    handle = open_locked_round(results_fd, r_name)
                except OSError as exc:
                    self._session._record_error(rel_round, exc)
                    self._finish()
                    return "done"
                if handle is None or handle.state is None:
                    if handle is not None:
                        handle.release()
                    self._finish()
                    return "done"
                self._handle = handle
                if handle.state.finished_at is not None:
                    self._stage = "clean_channel"
                else:
                    self._stage = "check_attempts"
                continue

            if self._stage == "check_attempts":
                assert self._handle is not None
                r_name = round_dir_name(self._round_id)
                rel_round = f"{RESULTS_DIR_NAME}/{r_name}"
                if self._attempt_scanner is None:
                    try:
                        self._attempt_scanner = os.scandir(self._handle.round_fd)
                    except OSError as exc:
                        self._session._record_error(rel_round, exc)
                        self._finish()
                        return "done"

                try:
                    entry = next(self._attempt_scanner)
                except StopIteration:
                    self._attempt_scanner.close()
                    self._attempt_scanner = None
                    # All attempts confirmed stopped; persist abandoned_observed_at first time only.
                    try:
                        self._handle.mark_abandoned_observed(self._session._now_fn())
                    except (OSError, ValueError) as exc:
                        if isinstance(exc, OSError):
                            self._session._record_error(
                                f"{rel_round}/{ROUND_STATE_NAME}", exc
                            )
                        self._finish()
                        return "done"
                    self._stage = "clean_channel"
                    continue
                except OSError as exc:
                    self._session._record_error(rel_round, exc)
                    self._finish()
                    return "done"

                budget.consume()
                if parse_attempt_dir_name(entry.name) is None:
                    continue

                attempt_rel = f"{rel_round}/{entry.name}"
                attempt_fd: int | None = None
                try:
                    attempt_fd = open_existing_dir(
                        self._handle.round_fd, entry.name, require_same_mount=True
                    )
                    if not verify_same_entry(
                        self._handle.round_fd, entry.name, attempt_fd
                    ):
                        self._finish()
                        return "done"
                    proc_state = read_process_state(attempt_fd)
                except OSError as exc:
                    self._session._record_error(attempt_rel, exc)
                    self._finish()
                    return "done"
                finally:
                    if attempt_fd is not None:
                        os.close(attempt_fd)

                if proc_state is None or proc_state.state == "starting":
                    self._finish()
                    return "done"
                if proc_state.state == "running":
                    assert proc_state.pgid is not None
                    if not self._session._group_is_absent_fn(proc_state.pgid):
                        self._finish()
                        return "done"
                continue

            if self._stage == "clean_channel":
                assert self._session._root_fd is not None
                assert self._session._root_mount is not None
                ch_name = channel_dir_name(self._round_id)
                if self._deleter is None:
                    try:
                        os.lstat(ch_name, dir_fd=self._session._root_fd)
                    except FileNotFoundError:
                        self._stage = "check_expiry"
                        continue
                    except OSError as exc:
                        self._session._record_error(ch_name, exc)
                        self._finish()
                        return "done"
                    self._deleter = _SafeTreeDeleter(
                        self._session._root_fd,
                        ch_name,
                        ch_name,
                        self._session._root_mount,
                        on_error=self._session._record_error,
                    )
                status = self._deleter.step(budget, should_stop)
                if status == "paused":
                    return "paused"
                channel_failed = self._deleter.had_error
                self._deleter.close()
                self._deleter = None
                if channel_failed:
                    # Preserve paired result when channel cleanup fails.
                    self._finish()
                    return "done"
                self._stage = "check_expiry"
                continue

            if self._stage == "check_expiry":
                assert self._handle is not None and self._handle.state is not None
                ended_at = self._handle.state.effective_ended_at
                now = self._session._now_fn()
                if (
                    ended_at is None
                    or ended_at > now
                    or (now - ended_at) < RETENTION_PERIOD_SECONDS
                ):
                    self._finish()
                    return "done"

                results_fd = self._session._get_results_fd()
                deleting_fd = self._session._ensure_deleting_fd()
                r_name = round_dir_name(self._round_id)
                rel_round = f"{RESULTS_DIR_NAME}/{r_name}"
                if results_fd is None or deleting_fd is None:
                    self._finish()
                    return "done"

                try:
                    if mount_identity(results_fd) != mount_identity(deleting_fd):
                        raise OSError(
                            errno.EXDEV,
                            "Deleting zone is on a different mount",
                            rel_round,
                        )
                    try:
                        os.lstat(self._round_id, dir_fd=deleting_fd)
                    except FileNotFoundError:
                        pass
                    else:
                        raise OSError(
                            errno.EEXIST,
                            "Deleting destination already exists",
                            rel_round,
                        )
                    if not verify_same_entry(results_fd, r_name, self._handle.round_fd):
                        self._finish()
                        return "done"
                    os.rename(
                        r_name,
                        self._round_id,
                        src_dir_fd=results_fd,
                        dst_dir_fd=deleting_fd,
                    )
                except OSError as exc:
                    self._session._record_error(rel_round, exc)
                    self._finish()
                    return "done"

                try:
                    _fsync_dir(deleting_fd)
                    _fsync_dir(results_fd)
                except OSError:
                    pass

                # Release round.lock only after the round is atomically moved to deleting/.
                self._release_handle()
                assert self._session._deleting_mount is not None
                self._deleter = _SafeTreeDeleter(
                    deleting_fd,
                    self._round_id,
                    f"{MAINTENANCE_DIR_NAME}/{DELETING_DIR_NAME}/{self._round_id}",
                    self._session._deleting_mount,
                    on_error=self._session._record_error,
                )
                self._stage = "delete_moved"
                budget.consume()
                continue

            if self._stage == "delete_moved":
                assert self._deleter is not None
                status = self._deleter.step(budget, should_stop)
                if status == "paused":
                    return "paused"
                self._finish()
                return "done"

        return "done" if self._stage == "done" else "paused"

    def close(self) -> None:
        self._finish()


class RetentionScanSession:
    """Single-trigger, cross-batch resumable retention scan over a verified browser root."""

    def __init__(
        self,
        root: Path,
        *,
        stop_event: threading.Event | None = None,
        batch_size: int = SCAN_BATCH_SIZE,
        budget_seconds: float = SCAN_BUDGET_SECONDS,
        now_fn: Callable[[], int] = utc_now_seconds,
        monotonic_fn: Callable[[], float] = time.monotonic,
        group_is_absent_fn: Callable[[int], bool] | None = None,
    ) -> None:
        if type(batch_size) is not int or batch_size < 1:
            raise ValueError("batch_size must be a positive integer")
        if not math.isfinite(budget_seconds) or budget_seconds < 0:
            raise ValueError("budget_seconds must be non-negative")
        self._root = root
        self._stop_event = stop_event if stop_event is not None else threading.Event()
        self._batch_size = batch_size
        self._budget_seconds = budget_seconds
        self._now_fn = now_fn
        self._monotonic_fn = monotonic_fn
        self._group_is_absent_fn = (
            group_is_absent_fn
            if group_is_absent_fn is not None
            else _default_group_is_absent
        )

        self._deadline: float | None = None
        self._phase: Literal[
            "init", "deleting_zone", "root_scan", "results_scan", "commit", "done"
        ] = "init"
        self._outcome: ScanOutcome | None = None
        self._traversal_error = False
        self._closed = False
        self._batches_run = 0
        self._entries_processed = 0

        self._root_fd: int | None = None
        self._root_mount: int | None = None
        self._retention_fd: int | None = None
        self._scan_lock: FileLock | None = None
        self._deleting_fd: int | None = None
        self._deleting_mount: int | None = None
        self._results_fd: int | None = None
        self._results_missing = False
        self._results_unreadable = False

        self._deleting_scanner: _Scandir | None = None
        self._root_scanner: _Scandir | None = None
        self._results_scanner: _Scandir | None = None
        self._active_deleter: _SafeTreeDeleter | None = None
        self._active_round: _RoundEvaluation | None = None

    @property
    def done(self) -> bool:
        return self._phase == "done"

    @property
    def outcome(self) -> ScanOutcome | None:
        return self._outcome

    @property
    def batches_run(self) -> int:
        return self._batches_run

    @property
    def entries_processed(self) -> int:
        return self._entries_processed

    def _should_stop(self) -> bool:
        if self._stop_event.is_set():
            return True
        return self._deadline is not None and self._monotonic_fn() >= self._deadline

    def _stop_outcome(self) -> ScanOutcome:
        return "stopped" if self._stop_event.is_set() else "budget_exhausted"

    def _record_error(self, item: str, exc: OSError) -> None:
        _record_diagnostic(self._retention_fd, now=self._now_fn(), item=item, exc=exc)

    def _get_results_fd(self) -> int | None:
        if self._results_fd is not None:
            return self._results_fd
        if self._results_missing or self._results_unreadable or self._root_fd is None:
            return None
        try:
            self._results_fd = open_private_dir(
                self._root_fd, RESULTS_DIR_NAME, create=False
            )
            return self._results_fd
        except FileNotFoundError:
            self._results_missing = True
            return None
        except OSError as exc:
            self._results_unreadable = True
            self._traversal_error = True
            self._record_error(RESULTS_DIR_NAME, exc)
            return None

    def _ensure_deleting_fd(self) -> int | None:
        if self._deleting_fd is not None:
            return self._deleting_fd
        if self._retention_fd is None:
            return None
        try:
            self._deleting_fd = open_private_dir(
                self._retention_fd, DELETING_DIR_NAME, create=True
            )
            self._deleting_mount = mount_identity(self._deleting_fd)
            return self._deleting_fd
        except OSError as exc:
            self._record_error(f"{MAINTENANCE_DIR_NAME}/{DELETING_DIR_NAME}", exc)
            return None

    def _finish_session(self, outcome: ScanOutcome) -> bool:
        self._outcome = outcome
        self._phase = "done"
        return False

    def _init_phase(self) -> bool:
        if self._should_stop():
            return self._finish_session(self._stop_outcome())
        try:
            self._root_fd = open_browser_root(self._root)
            self._root_mount = mount_identity(self._root_fd)
        except OSError, ValueError:
            return self._finish_session("init_failed")

        try:
            self._retention_fd = open_private_dir(
                self._root_fd, MAINTENANCE_DIR_NAME, create=True
            )
        except OSError:
            return self._finish_session("init_failed")

        try:
            self._scan_lock = acquire_scan_lock(self._retention_fd)
        except OSError as exc:
            self._record_error(f"{MAINTENANCE_DIR_NAME}/{SCAN_LOCK_NAME}", exc)
            return self._finish_session("init_failed")
        if self._scan_lock is None:
            return self._finish_session("lock_busy")

        try:
            scan_state = read_scan_state(self._retention_fd)
        except OSError as exc:
            self._record_error(f"{MAINTENANCE_DIR_NAME}/{SCAN_STATE_NAME}", exc)
            return self._finish_session("init_failed")

        if not is_scan_due(scan_state, self._now_fn()):
            return self._finish_session("not_due")

        self._phase = "deleting_zone"
        return True

    def _step_deleting_zone(self, budget: _BatchBudget) -> bool:
        assert self._retention_fd is not None
        if self._active_deleter is not None:
            status = self._active_deleter.step(budget, self._should_stop)
            if status == "paused":
                return True
            self._active_deleter.close()
            self._active_deleter = None

        if self._deleting_scanner is None:
            if self._deleting_fd is None:
                try:
                    self._deleting_fd = open_private_dir(
                        self._retention_fd, DELETING_DIR_NAME, create=False
                    )
                    self._deleting_mount = mount_identity(self._deleting_fd)
                except FileNotFoundError:
                    self._phase = "root_scan"
                    return True
                except OSError as exc:
                    self._traversal_error = True
                    self._record_error(
                        f"{MAINTENANCE_DIR_NAME}/{DELETING_DIR_NAME}", exc
                    )
                    self._phase = "root_scan"
                    return True
            try:
                self._deleting_scanner = os.scandir(self._deleting_fd)
            except OSError as exc:
                self._traversal_error = True
                self._record_error(f"{MAINTENANCE_DIR_NAME}/{DELETING_DIR_NAME}", exc)
                self._phase = "root_scan"
                return True

        while budget.remaining > 0:
            if self._should_stop():
                return True
            try:
                entry = next(self._deleting_scanner)
            except StopIteration:
                self._deleting_scanner.close()
                self._deleting_scanner = None
                self._phase = "root_scan"
                return True
            except OSError as exc:
                self._deleting_scanner.close()
                self._deleting_scanner = None
                self._traversal_error = True
                self._record_error(f"{MAINTENANCE_DIR_NAME}/{DELETING_DIR_NAME}", exc)
                self._phase = "root_scan"
                return True

            budget.consume()
            if not is_valid_round_id(entry.name):
                continue
            assert self._deleting_fd is not None and self._deleting_mount is not None
            self._active_deleter = _SafeTreeDeleter(
                self._deleting_fd,
                entry.name,
                f"{MAINTENANCE_DIR_NAME}/{DELETING_DIR_NAME}/{entry.name}",
                self._deleting_mount,
                on_error=self._record_error,
            )
            status = self._active_deleter.step(budget, self._should_stop)
            if status == "paused":
                return True
            self._active_deleter.close()
            self._active_deleter = None
        return True

    def _step_active_round(self, budget: _BatchBudget) -> bool:
        assert self._active_round is not None
        status = self._active_round.step(budget, self._should_stop)
        if status == "paused":
            return False
        self._active_round.close()
        self._active_round = None
        return True

    def _step_root_scan(self, budget: _BatchBudget) -> bool:
        assert self._root_fd is not None
        if self._active_round is not None and not self._step_active_round(budget):
            return True

        if self._root_scanner is None:
            try:
                self._root_scanner = os.scandir(self._root_fd)
            except OSError as exc:
                self._traversal_error = True
                self._record_error(".", exc)
                self._phase = "commit"
                return True

        while budget.remaining > 0:
            if self._should_stop():
                return True
            try:
                entry = next(self._root_scanner)
            except StopIteration:
                self._root_scanner.close()
                self._root_scanner = None
                self._phase = "results_scan"
                return True
            except OSError as exc:
                self._root_scanner.close()
                self._root_scanner = None
                self._traversal_error = True
                self._record_error(".", exc)
                self._phase = "commit"
                return True

            budget.consume()
            round_id = parse_channel_dir_name(entry.name)
            if round_id is None:
                continue
            try:
                info = os.lstat(entry.name, dir_fd=self._root_fd)
            except FileNotFoundError:
                continue
            except OSError as exc:
                self._record_error(entry.name, exc)
                continue
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                continue
            self._active_round = _RoundEvaluation(self, round_id)
            if not self._step_active_round(budget):
                return True
        return True

    def _step_results_scan(self, budget: _BatchBudget) -> bool:
        if self._active_round is not None and not self._step_active_round(budget):
            return True

        if self._results_scanner is None:
            results_fd = self._get_results_fd()
            if results_fd is None:
                self._phase = "commit"
                return True
            try:
                self._results_scanner = os.scandir(results_fd)
            except OSError as exc:
                self._traversal_error = True
                self._record_error(RESULTS_DIR_NAME, exc)
                self._phase = "commit"
                return True

        while budget.remaining > 0:
            if self._should_stop():
                return True
            try:
                entry = next(self._results_scanner)
            except StopIteration:
                self._results_scanner.close()
                self._results_scanner = None
                self._phase = "commit"
                return True
            except OSError as exc:
                self._results_scanner.close()
                self._results_scanner = None
                self._traversal_error = True
                self._record_error(RESULTS_DIR_NAME, exc)
                self._phase = "commit"
                return True

            budget.consume()
            round_id = parse_round_dir_name(entry.name)
            if round_id is None:
                continue
            self._active_round = _RoundEvaluation(self, round_id)
            if not self._step_active_round(budget):
                return True
        return True

    def _commit_phase(self) -> bool:
        if self._should_stop():
            return self._finish_session(self._stop_outcome())
        if self._traversal_error:
            return self._finish_session("traversal_error")
        assert self._retention_fd is not None
        try:
            write_scan_state(
                self._retention_fd,
                ScanState(last_scan_finished_at=self._now_fn()),
            )
        except OSError as exc:
            self._record_error(f"{MAINTENANCE_DIR_NAME}/{SCAN_STATE_NAME}", exc)
            return self._finish_session("traversal_error")
        return self._finish_session("completed")

    def step_batch(self) -> bool:
        """Advance the scan by at most batch_size directory entries.

        Returns True while more batches remain, or False once the scan is finished,
        stopped, budget-exhausted, skipped, or failed. Caller must call close()
        after the final batch returns to release iterators, fds, and locks.
        """
        if self._closed:
            raise ValueError("Scan session has already been closed")
        if self._phase == "done":
            return False
        if self._deadline is None:
            self._deadline = self._monotonic_fn() + self._budget_seconds

        self._batches_run += 1
        budget = _BatchBudget(remaining=self._batch_size)

        while self._phase != "done":
            if self._should_stop():
                self._entries_processed += budget.processed
                return self._finish_session(self._stop_outcome())
            if self._phase == "init":
                if not self._init_phase():
                    self._entries_processed += budget.processed
                    return False
                continue
            if self._phase == "commit":
                self._entries_processed += budget.processed
                return self._commit_phase()
            if budget.remaining <= 0:
                self._entries_processed += budget.processed
                return True
            if self._phase == "deleting_zone":
                self._step_deleting_zone(budget)
            elif self._phase == "root_scan":
                self._step_root_scan(budget)
            elif self._phase == "results_scan":
                self._step_results_scan(budget)

        self._entries_processed += budget.processed
        return False

    def close(self) -> None:
        """Release all iterators, directory fds, and locks in reverse dependency order."""
        if self._closed:
            return
        self._closed = True
        # ExitStack runs every release even if an earlier close reports an error.
        with ExitStack() as resources:
            for fd in (self._root_fd, self._retention_fd):
                if fd is not None:
                    resources.callback(os.close, fd)
            if self._scan_lock is not None:
                resources.callback(self._scan_lock.release)
            for fd in (self._results_fd, self._deleting_fd):
                if fd is not None:
                    resources.callback(os.close, fd)
            for scanner in (
                self._root_scanner,
                self._results_scanner,
                self._deleting_scanner,
            ):
                if scanner is not None:
                    resources.callback(scanner.close)
            if self._active_round is not None:
                resources.callback(self._active_round.close)
            if self._active_deleter is not None:
                resources.callback(self._active_deleter.close)

    def __enter__(self) -> RetentionScanSession:
        if self._closed:
            raise ValueError("Cannot enter a closed scan session")
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()


class _ScanSession(Protocol):
    def step_batch(self) -> bool: ...
    def close(self) -> None: ...


class RetentionCoordinator:
    """Per-runner coordinator scheduling single-in-flight batched scans per browser root."""

    def __init__(
        self,
        *,
        session_factory: Callable[[Path, threading.Event], _ScanSession] | None = None,
    ) -> None:
        self._session_factory: Callable[[Path, threading.Event], _ScanSession] = (
            session_factory
            or (
                lambda root, stop_event: RetentionScanSession(
                    root, stop_event=stop_event
                )
            )
        )
        self._tasks: dict[Path, asyncio.Task[None]] = {}
        self._stop_events: dict[Path, threading.Event] = {}
        self._stopped = False

    def active_roots(self) -> tuple[Path, ...]:
        return tuple(root for root, task in self._tasks.items() if not task.done())

    def schedule(self, root: Path) -> asyncio.Task[None] | None:
        """Schedule one batched scan task for root without performing disk I/O."""
        if self._stopped:
            return None
        existing = self._tasks.get(root)
        if existing is not None and not existing.done():
            return existing
        stop_event = threading.Event()
        task = asyncio.create_task(self._run(root, stop_event))
        self._stop_events[root] = stop_event
        self._tasks[root] = task

        def on_done(finished: asyncio.Task[None]) -> None:
            if self._tasks.get(root) is finished:
                self._tasks.pop(root, None)
                self._stop_events.pop(root, None)
            if finished.cancelled():
                return
            exc = finished.exception()
            if exc is not None:
                _DIAGNOSTIC_LOGGER.debug(
                    "retention task failed: %s", type(exc).__name__, exc_info=False
                )

        task.add_done_callback(on_done)
        return task

    async def _run(self, root: Path, stop_event: threading.Event) -> None:
        session: _ScanSession | None = None
        in_flight: asyncio.Task[bool] | None = None
        try:
            if stop_event.is_set():
                return
            session = self._session_factory(root, stop_event)
            while not stop_event.is_set():
                in_flight = asyncio.create_task(asyncio.to_thread(session.step_batch))
                has_more = await asyncio.shield(in_flight)
                in_flight = None
                if not has_more:
                    break
        except asyncio.CancelledError:
            stop_event.set()
            raise
        except Exception as exc:
            stop_event.set()
            _DIAGNOSTIC_LOGGER.debug(
                "retention scan raised %s", type(exc).__name__, exc_info=False
            )
        finally:
            stop_event.set()

            async def teardown() -> None:
                if in_flight is not None:
                    try:
                        await in_flight
                    except Exception as exc:
                        _DIAGNOSTIC_LOGGER.debug(
                            "retention batch failed: %s",
                            type(exc).__name__,
                            exc_info=False,
                        )
                if session is not None:
                    try:
                        await asyncio.to_thread(session.close)
                    except Exception as exc:
                        _DIAGNOSTIC_LOGGER.debug(
                            "retention close failed: %s",
                            type(exc).__name__,
                            exc_info=False,
                        )

            await _await_cleanup(asyncio.create_task(teardown()))

    async def stop(self) -> None:
        """Forbid new scans, signal in-flight batches to stop, and wait for clean teardown.

        Shields in-flight teardown from caller cancellation so resources are always
        released after background threads return, then propagates caller cancellation.
        """
        self._stopped = True
        for event in tuple(self._stop_events.values()):
            event.set()
        tasks = tuple(self._tasks.values())
        if not tasks:
            return

        async def wait_all() -> None:
            await asyncio.gather(*tasks, return_exceptions=True)

        await _await_cleanup(asyncio.create_task(wait_all()))
