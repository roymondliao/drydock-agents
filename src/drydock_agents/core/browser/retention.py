"""Private on-disk storage, v1 control formats, and non-blocking locks for browser retention."""

from __future__ import annotations

import errno
import fcntl
import json
import os
import re
import stat
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, TypeGuard
from uuid import uuid4

from drydock_agents.core.browser.files import (
    DIRECTORY,
    READ_FILE,
    mount_identity,
    open_directory,
)

SCHEMA_VERSION = 1
SCAN_INTERVAL_SECONDS = 7 * 24 * 60 * 60
RETENTION_PERIOD_SECONDS = 14 * 24 * 60 * 60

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
