"""Packaged agy Web tool hook contract, strict JSON matching, and read-only verification."""

from __future__ import annotations

import errno
import fcntl
import json
import os
import stat
import sys
from collections.abc import Generator
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from drydock_agents.core.browser.files import (
    DIRECTORY,
    READ_FILE,
    mount_identity,
    open_directory,
)
from drydock_agents.core import profiles
from drydock_agents.core.errors import WorkerError, diagnostic
from drydock_agents.core.harness_support import supported_versions, supports
from drydock_agents.core.schemas import TaskResult

HOOK_GROUP_NAME = "drydock-web-tools-v1"
HOOKS_REL_DIRS = (".gemini", "config")
HOOKS_FILENAME = "hooks.json"
WEB_HOOK_FEATURE = "web_hooks"

_INSTALL_LOCK_NAME = ".drydock-hooks.lock"
_MAX_HOOKS_BYTES = 1024 * 1024
_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_OPEN_DIR_FLAGS = DIRECTORY | _O_CLOEXEC
_OPEN_READ_FLAGS = READ_FILE | _O_CLOEXEC

WebHookStatus = Literal[
    "valid",
    "missing",
    "missing_group",
    "conflict",
    "invalid_json",
    "unsafe_path",
    "unreadable",
]


@dataclass(frozen=True, slots=True)
class WebHookInspection:
    """Result of read-only verification of <profile>/.gemini/config/hooks.json."""

    status: WebHookStatus
    path: Path
    detail: str | None = None
    data: dict[str, Any] | None = field(default=None, repr=False)
    stat_info: os.stat_result | None = field(default=None, repr=False)

    @property
    def ok(self) -> bool:
        return self.status == "valid"


def hooks_path(profile: Path) -> Path:
    """Return the fixed hooks.json path under an agy profile."""
    return profile.joinpath(*HOOKS_REL_DIRS, HOOKS_FILENAME)


def supports_web_hooks(version: str | None, *, platform: str | None = None) -> bool:
    """Return True only for explicitly verified agy Web hook version/platform pairs."""
    return supports("agy", WEB_HOOK_FEATURE, version, platform=platform)


def supported_web_hook_versions() -> str:
    return supported_versions("agy", WEB_HOOK_FEATURE)


def _reject_constant(token: str) -> None:
    raise ValueError(f"Unsupported JSON constant: {token}")


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key!r}")
        result[key] = value
    return result


def parse_hooks_json(raw: bytes) -> dict[str, Any]:
    """Strictly decode a UTF-8 JSON object, rejecting duplicate keys and non-JSON constants."""
    text = raw.decode("utf-8")
    parsed = json.loads(
        text,
        object_pairs_hook=_no_duplicate_keys,
        parse_constant=_reject_constant,
    )
    if not isinstance(parsed, dict):
        raise ValueError("Expected top-level JSON object")
    return parsed


def json_values_equal(left: object, right: object) -> bool:
    """Strict JSON value comparison: ignores object key order, enforces exact types and list order."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        assert isinstance(right, dict)
        if left.keys() != right.keys():
            return False
        return all(json_values_equal(left[key], right[key]) for key in left)
    if isinstance(left, list):
        assert isinstance(right, list)
        if len(left) != len(right):
            return False
        return all(json_values_equal(a, b) for a, b in zip(left, right, strict=True))
    return left == right


@cache
def _cached_packaged_hook() -> tuple[str, dict[str, Any]]:
    raw = files("drydock_agents.adapters.agy").joinpath(HOOKS_FILENAME).read_bytes()
    parsed = parse_hooks_json(raw)
    if tuple(parsed.keys()) != (HOOK_GROUP_NAME,) or not isinstance(
        parsed[HOOK_GROUP_NAME], dict
    ):
        raise ValueError("Packaged agy hooks.json must define a single managed group")
    return HOOK_GROUP_NAME, parsed[HOOK_GROUP_NAME]


def load_packaged_web_hook() -> tuple[str, dict[str, Any]]:
    """Load the single managed Drydock Web hook group from package resources."""
    name, group = _cached_packaged_hook()
    return name, deepcopy(group)


def inspect_hooks_mapping(
    data: dict[str, Any],
    path: Path,
    *,
    stat_info: os.stat_result | None = None,
) -> WebHookInspection:
    """Compare a parsed hooks.json object against the packaged Drydock group."""
    group_name, expected = _cached_packaged_hook()
    if group_name not in data:
        return WebHookInspection(
            status="missing_group",
            path=path,
            detail=f"Missing managed hook group {group_name}",
            data=data,
            stat_info=stat_info,
        )
    actual = data[group_name]
    if json_values_equal(actual, expected):
        return WebHookInspection(
            status="valid",
            path=path,
            data=data,
            stat_info=stat_info,
        )
    detail = (
        "Managed hook group is disabled"
        if isinstance(actual, dict) and actual.get("enabled") is False
        else "Managed hook group differs from packaged rule"
    )
    return WebHookInspection(
        status="conflict",
        path=path,
        detail=detail,
        data=data,
        stat_info=stat_info,
    )


def _read_bounded(fd: int, limit: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = os.read(fd, min(65536, limit + 1 - total))
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
        if total > limit:
            raise ValueError("Hooks configuration exceeds size limit")
    return b"".join(chunks)


def _read_hooks_snapshot(
    config_fd: int, target: Path, *, expected_mount: int
) -> tuple[WebHookInspection, bytes | None]:
    """Read hooks.json relative to config_fd and return both inspection and raw bytes."""
    fd: int | None = None
    try:
        try:
            fd = os.open(HOOKS_FILENAME, _OPEN_READ_FLAGS, dir_fd=config_fd)
        except FileNotFoundError:
            return WebHookInspection(status="missing", path=target), None
        except PermissionError:
            return (
                WebHookInspection(
                    status="unreadable",
                    path=target,
                    detail="Hooks configuration is not readable",
                ),
                None,
            )
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENOTDIR, errno.EISDIR):
                return (
                    WebHookInspection(
                        status="unsafe_path",
                        path=target,
                        detail="Hooks configuration must be a regular file, not a symlink",
                    ),
                    None,
                )
            return (
                WebHookInspection(
                    status="unreadable",
                    path=target,
                    detail="Could not open hooks configuration",
                ),
                None,
            )

        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_nlink != 1
        ):
            return (
                WebHookInspection(
                    status="unsafe_path",
                    path=target,
                    detail="Hooks configuration must be a single-link account-owned regular file",
                ),
                None,
            )
        if mount_identity(fd) != expected_mount:
            return (
                WebHookInspection(
                    status="unsafe_path",
                    path=target,
                    detail="Hooks configuration crosses filesystem mount boundary",
                ),
                None,
            )
        if info.st_size > _MAX_HOOKS_BYTES:
            return (
                WebHookInspection(
                    status="invalid_json",
                    path=target,
                    detail="Hooks configuration exceeds size limit",
                ),
                None,
            )
        try:
            raw = _read_bounded(fd, _MAX_HOOKS_BYTES)
        except PermissionError:
            return (
                WebHookInspection(
                    status="unreadable",
                    path=target,
                    detail="Hooks configuration is not readable",
                ),
                None,
            )
        except OSError:
            return (
                WebHookInspection(
                    status="unreadable",
                    path=target,
                    detail="Could not read hooks configuration",
                ),
                None,
            )
        except ValueError:
            return (
                WebHookInspection(
                    status="invalid_json",
                    path=target,
                    detail="Hooks configuration exceeds size limit",
                ),
                None,
            )
    finally:
        if fd is not None:
            os.close(fd)

    try:
        parsed = parse_hooks_json(raw)
    except UnicodeDecodeError, ValueError, RecursionError:
        return (
            WebHookInspection(
                status="invalid_json",
                path=target,
                detail="Hooks configuration must be a valid JSON object without duplicate keys",
                stat_info=info,
            ),
            raw,
        )
    return inspect_hooks_mapping(parsed, target, stat_info=info), raw


def read_hooks_in_dir(
    config_fd: int, target: Path, *, expected_mount: int
) -> WebHookInspection:
    """Read and validate hooks.json relative to an open config directory fd without writing."""
    inspection, _ = _read_hooks_snapshot(
        config_fd, target, expected_mount=expected_mount
    )
    return inspection


def _open_profile(profile: Path) -> int:
    # The OS account home may be a mount alias. The Drydock subtree itself
    # must still pass the component-by-component, no-symlink checks.
    home = profiles.account_home()
    if profile.is_relative_to(home):
        profile = home.resolve(strict=True) / profile.relative_to(home)
    return open_directory(profile)


def verify_web_hook(profile: Path) -> WebHookInspection:
    """Strictly verify <profile>/.gemini/config/hooks.json without creating or modifying files."""
    target = hooks_path(profile)
    fd: int | None = None
    try:
        try:
            fd = _open_profile(profile)
        except FileNotFoundError:
            return WebHookInspection(status="missing", path=target)
        except PermissionError:
            return WebHookInspection(
                status="unreadable",
                path=target,
                detail="Profile directory is not accessible",
            )
        except OSError, ValueError:
            return WebHookInspection(
                status="unsafe_path",
                path=target,
                detail="Profile directory must be an owner-only real directory",
            )

        uid = os.getuid()
        root_info = os.fstat(fd)
        if (
            not stat.S_ISDIR(root_info.st_mode)
            or root_info.st_uid != uid
            or (root_info.st_mode & 0o077) != 0
            or (root_info.st_mode & 0o700) != 0o700
        ):
            return WebHookInspection(
                status="unsafe_path",
                path=target,
                detail="Profile directory must be an accessible owner-only directory (0700)",
            )
        root_mount = mount_identity(fd)

        for segment in HOOKS_REL_DIRS:
            child: int | None = None
            try:
                child = os.open(segment, _OPEN_DIR_FLAGS, dir_fd=fd)
                child_info = os.fstat(child)
                if not stat.S_ISDIR(child_info.st_mode) or child_info.st_uid != uid:
                    return WebHookInspection(
                        status="unsafe_path",
                        path=target,
                        detail=f"Directory {segment!r} must be an account-owned real directory",
                    )
                if mount_identity(child) != root_mount:
                    return WebHookInspection(
                        status="unsafe_path",
                        path=target,
                        detail=f"Directory {segment!r} crosses filesystem mount boundary",
                    )
                prev = fd
                fd = child
                child = None
                os.close(prev)
            except FileNotFoundError:
                return WebHookInspection(status="missing", path=target)
            except PermissionError:
                return WebHookInspection(
                    status="unreadable",
                    path=target,
                    detail=f"Directory {segment!r} is not accessible",
                )
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    return WebHookInspection(
                        status="unsafe_path",
                        path=target,
                        detail=f"Directory {segment!r} must not be a symlink or non-directory",
                    )
                return WebHookInspection(
                    status="unreadable",
                    path=target,
                    detail=f"Could not open directory {segment!r}",
                )
            finally:
                if child is not None:
                    os.close(child)

        return read_hooks_in_dir(fd, target, expected_mount=root_mount)
    finally:
        if fd is not None:
            os.close(fd)


def require_web_hook_preflight(
    task: TaskResult, *, platform: str | None = None
) -> None:
    """Read-only check of agy version/platform support and hooks.json before web=false dispatch."""
    if task.web:
        return
    current_platform = platform or sys.platform
    if not supports_web_hooks(task.version, platform=current_platform):
        raise WorkerError(
            diagnostic(
                "agy_web_hook_unsupported",
                backend="agy",
                field="web",
                value=False,
                layer="harness",
                detected=task.version or "version unknown",
                platform=current_platform,
                verified=supported_web_hook_versions(),
            )
        )
    if not task.config_dir:
        raise WorkerError(
            diagnostic(
                "agy_web_hook_invalid",
                backend="agy",
                field="web",
                value=False,
                layer="profile",
                setting=HOOK_GROUP_NAME,
                path="<unset>",
                reason="dedicated agy profile directory is not configured",
            )
        )
    inspection = verify_web_hook(Path(task.config_dir))
    if inspection.ok:
        return
    if inspection.status in ("missing", "missing_group"):
        raise WorkerError(
            diagnostic(
                "agy_web_hook_missing",
                backend="agy",
                field="web",
                value=False,
                layer="profile",
                setting=HOOK_GROUP_NAME,
                path=str(inspection.path),
                detail=inspection.detail,
            )
        )
    raise WorkerError(
        diagnostic(
            "agy_web_hook_invalid",
            backend="agy",
            field="web",
            value=False,
            layer="profile",
            setting=HOOK_GROUP_NAME,
            path=str(inspection.path),
            reason=inspection.detail or "hooks configuration is invalid",
        )
    )


def _install_error(
    target: Path, reason: str, *, detail: str | None = None
) -> WorkerError:
    return WorkerError(
        diagnostic(
            "configuration_invalid",
            backend="agy",
            layer="profile",
            setting=HOOK_GROUP_NAME,
            path=str(target),
            reason=reason,
            detail=detail,
        )
    )


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    written = 0
    while written < len(view):
        written += os.write(fd, view[written:])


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


@contextmanager
def _install_lock(
    profile_fd: int, *, expected_mount: int, target: Path
) -> Generator[None]:
    """Serialize concurrent init writers using a fixed 0600 lock file under profile_fd."""
    created = False
    fd: int | None = None
    locked = False
    try:
        try:
            fd = os.open(
                _INSTALL_LOCK_NAME,
                os.O_RDWR
                | os.O_CREAT
                | os.O_EXCL
                | os.O_NOFOLLOW
                | os.O_NONBLOCK
                | _O_CLOEXEC,
                0o600,
                dir_fd=profile_fd,
            )
            created = True
        except FileExistsError:
            fd = os.open(
                _INSTALL_LOCK_NAME,
                os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | _O_CLOEXEC,
                dir_fd=profile_fd,
            )
        if os.get_inheritable(fd):
            os.set_inheritable(fd, False)
        if created:
            os.fchmod(fd, 0o600)
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_nlink != 1
            or mount_identity(fd) != expected_mount
        ):
            raise _install_error(
                target,
                "agy hook install lock is unsafe",
                detail="Remove or fix the lock file under the agy profile and rerun dry-worker init.",
            )
        fcntl.flock(fd, fcntl.LOCK_EX)
        locked = True
        yield
    except WorkerError:
        raise
    except OSError as exc:
        raise _install_error(
            target,
            "could not acquire agy hook install lock",
            detail="Check ownership and permissions under the agy profile, then rerun dry-worker init.",
        ) from exc
    finally:
        if fd is not None:
            if locked:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
            os.close(fd)


def _open_or_create_config_dir(
    profile_fd: int, *, expected_mount: int, target: Path
) -> int:
    uid = os.getuid()
    parent_fd = profile_fd
    owned_fd: int | None = None
    try:
        for segment in HOOKS_REL_DIRS:
            try:
                os.mkdir(segment, 0o700, dir_fd=parent_fd)
            except FileExistsError:
                pass
            child: int | None = os.open(segment, _OPEN_DIR_FLAGS, dir_fd=parent_fd)
            try:
                info = os.fstat(child)
                if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid:
                    raise _install_error(
                        target,
                        f"directory {segment!r} is not an account-owned directory",
                        detail="Fix the directory path and rerun dry-worker init.",
                    )
                if mount_identity(child) != expected_mount:
                    raise _install_error(
                        target,
                        f"directory {segment!r} crosses a filesystem mount boundary",
                        detail="Ensure the agy profile stays on a single filesystem and rerun dry-worker init.",
                    )
                prev = owned_fd
                owned_fd = child
                parent_fd = child
                child = None
                if prev is not None:
                    os.close(prev)
            finally:
                if child is not None:
                    os.close(child)
        assert owned_fd is not None
        result = owned_fd
        owned_fd = None
        return result
    except WorkerError:
        raise
    except OSError as exc:
        raise _install_error(
            target,
            "could not prepare the agy hooks directory",
            detail="Ensure .gemini/config is an accessible real directory (not a symlink), then rerun dry-worker init.",
        ) from exc
    finally:
        if owned_fd is not None:
            os.close(owned_fd)


def _write_staged_temp(config_fd: int, payload: bytes) -> tuple[str, os.stat_result]:
    temp_name = f".{HOOKS_FILENAME}.tmp-{uuid4().hex}"
    fd: int | None = os.open(
        temp_name,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | _O_CLOEXEC,
        0o600,
        dir_fd=config_fd,
    )
    temp_info: os.stat_result | None = None
    try:
        if os.get_inheritable(fd):
            os.set_inheritable(fd, False)
        os.fchmod(fd, 0o600)
        temp_info = os.fstat(fd)
        _write_all(fd, payload)
        os.fsync(fd)
        close_fd = fd
        fd = None
        os.close(close_fd)
        return temp_name, temp_info
    except BaseException:
        if fd is not None:
            os.close(fd)
        _unlink_if_same_inode(config_fd, temp_name, temp_info)
        raise


def _same_snapshot(
    before: WebHookInspection,
    before_raw: bytes | None,
    after: WebHookInspection,
    after_raw: bytes | None,
) -> bool:
    if before.stat_info is None or after.stat_info is None:
        return False
    return (
        before.stat_info.st_ino == after.stat_info.st_ino
        and before.stat_info.st_dev == after.stat_info.st_dev
        and before_raw == after_raw
    )


def install_web_hook(profile: Path) -> Path:
    """Install or verify the managed agy Web hook group under <profile>/.gemini/config/hooks.json."""
    target = hooks_path(profile)
    profile_fd: int | None = None
    config_fd: int | None = None
    try:
        try:
            profile_fd = _open_profile(profile)
        except (OSError, ValueError) as exc:
            raise _install_error(
                target,
                "could not safely open the dedicated agy profile",
                detail="Check profile ownership and permissions, then rerun dry-worker init.",
            ) from exc

        root_info = os.fstat(profile_fd)
        if (
            not stat.S_ISDIR(root_info.st_mode)
            or root_info.st_uid != os.getuid()
            or (root_info.st_mode & 0o077) != 0
            or (root_info.st_mode & 0o700) != 0o700
        ):
            raise _install_error(
                target,
                "dedicated agy profile must be an owner-only directory (0700)",
                detail="Fix profile permissions and rerun dry-worker init.",
            )
        root_mount = mount_identity(profile_fd)

        with _install_lock(profile_fd, expected_mount=root_mount, target=target):
            config_fd = _open_or_create_config_dir(
                profile_fd, expected_mount=root_mount, target=target
            )
            inspection, original_raw = _read_hooks_snapshot(
                config_fd, target, expected_mount=root_mount
            )
            if inspection.status == "valid":
                return target
            if inspection.status == "conflict":
                raise _install_error(
                    target,
                    f"existing {HOOK_GROUP_NAME} hook group conflicts with Drydock's rule",
                    detail=(
                        f"{inspection.detail}. Resolve or remove {HOOK_GROUP_NAME} in "
                        f"{target} and rerun dry-worker init."
                    ),
                )
            if inspection.status in ("invalid_json", "unsafe_path", "unreadable"):
                raise _install_error(
                    target,
                    inspection.detail or "could not read hooks configuration",
                    detail=f"Fix {target} and rerun dry-worker init.",
                )

            group_name, group = load_packaged_web_hook()
            payload = (json.dumps({group_name: group}, indent=2) + "\n").encode()
            if original_raw is not None:
                # Preserve user-owned values verbatim, including arbitrary-precision
                # JSON numbers that would change during a decode/encode round trip.
                prefix = original_raw.rstrip()[:-1]
                payload = prefix + (b"," if inspection.data else b"") + payload[1:]
            if len(payload) > _MAX_HOOKS_BYTES:
                raise _install_error(
                    target, "merged hooks configuration exceeds size limit"
                )

            try:
                temp_name, temp_info = _write_staged_temp(config_fd, payload)
            except OSError as exc:
                raise _install_error(
                    target,
                    "could not write staged agy hooks configuration",
                    detail=f"Check write permissions for {target.parent} and rerun dry-worker init.",
                ) from exc

            replaced = False
            try:
                if inspection.status == "missing":
                    try:
                        os.link(
                            temp_name,
                            HOOKS_FILENAME,
                            src_dir_fd=config_fd,
                            dst_dir_fd=config_fd,
                        )
                    except FileExistsError as exc:
                        raise _install_error(
                            target,
                            "hooks configuration appeared concurrently during installation",
                            detail=f"Inspect {target} and rerun dry-worker init.",
                        ) from exc
                    _unlink_if_same_inode(config_fd, temp_name, temp_info)
                    replaced = True
                else:
                    current, current_raw = _read_hooks_snapshot(
                        config_fd, target, expected_mount=root_mount
                    )
                    if not _same_snapshot(
                        inspection, original_raw, current, current_raw
                    ):
                        raise _install_error(
                            target,
                            "hooks configuration changed concurrently before publish",
                            detail=f"Inspect {target} and rerun dry-worker init.",
                        )
                    os.replace(
                        temp_name,
                        HOOKS_FILENAME,
                        src_dir_fd=config_fd,
                        dst_dir_fd=config_fd,
                    )
                    replaced = True
                _fsync_dir(config_fd)
            except WorkerError:
                raise
            except OSError as exc:
                raise _install_error(
                    target,
                    "could not publish agy hooks configuration",
                    detail=f"Check permissions for {target} and rerun dry-worker init.",
                ) from exc
            finally:
                if not replaced:
                    _unlink_if_same_inode(config_fd, temp_name, temp_info)

            return target
    finally:
        if config_fd is not None:
            os.close(config_fd)
        if profile_fd is not None:
            os.close(profile_fd)
