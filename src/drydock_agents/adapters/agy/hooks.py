"""Packaged agy Web tool hook contract, strict JSON matching, and read-only verification."""

from __future__ import annotations

import errno
import json
import os
import stat
from copy import deepcopy
from dataclasses import dataclass, field
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Any, Literal

from drydock_agents.core.browser.files import (
    DIRECTORY,
    READ_FILE,
    mount_identity,
    open_directory,
)
from drydock_agents.core.harness_support import supported_versions, supports

HOOK_GROUP_NAME = "drydock-web-tools-v1"
HOOKS_REL_DIRS = (".gemini", "config")
HOOKS_FILENAME = "hooks.json"
WEB_HOOK_FEATURE = "web_hooks"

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


def read_hooks_in_dir(
    config_fd: int, target: Path, *, expected_mount: int
) -> WebHookInspection:
    """Read and validate hooks.json relative to an open config directory fd without writing."""
    fd: int | None = None
    try:
        try:
            fd = os.open(HOOKS_FILENAME, _OPEN_READ_FLAGS, dir_fd=config_fd)
        except FileNotFoundError:
            return WebHookInspection(status="missing", path=target)
        except PermissionError:
            return WebHookInspection(
                status="unreadable",
                path=target,
                detail="Hooks configuration is not readable",
            )
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENOTDIR, errno.EISDIR):
                return WebHookInspection(
                    status="unsafe_path",
                    path=target,
                    detail="Hooks configuration must be a regular file, not a symlink",
                )
            return WebHookInspection(
                status="unreadable",
                path=target,
                detail="Could not open hooks configuration",
            )

        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_nlink != 1
        ):
            return WebHookInspection(
                status="unsafe_path",
                path=target,
                detail="Hooks configuration must be a single-link account-owned regular file",
            )
        if mount_identity(fd) != expected_mount:
            return WebHookInspection(
                status="unsafe_path",
                path=target,
                detail="Hooks configuration crosses filesystem mount boundary",
            )
        if info.st_size > _MAX_HOOKS_BYTES:
            return WebHookInspection(
                status="invalid_json",
                path=target,
                detail="Hooks configuration exceeds size limit",
            )
        try:
            raw = _read_bounded(fd, _MAX_HOOKS_BYTES)
        except PermissionError:
            return WebHookInspection(
                status="unreadable",
                path=target,
                detail="Hooks configuration is not readable",
            )
        except OSError:
            return WebHookInspection(
                status="unreadable",
                path=target,
                detail="Could not read hooks configuration",
            )
        except ValueError:
            return WebHookInspection(
                status="invalid_json",
                path=target,
                detail="Hooks configuration exceeds size limit",
            )
    finally:
        if fd is not None:
            os.close(fd)

    try:
        parsed = parse_hooks_json(raw)
    except UnicodeDecodeError, ValueError, RecursionError:
        return WebHookInspection(
            status="invalid_json",
            path=target,
            detail="Hooks configuration must be a valid JSON object without duplicate keys",
            stat_info=info,
        )
    return inspect_hooks_mapping(parsed, target, stat_info=info)


def verify_web_hook(profile: Path) -> WebHookInspection:
    """Strictly verify <profile>/.gemini/config/hooks.json without creating or modifying files."""
    target = hooks_path(profile)
    fd: int | None = None
    try:
        try:
            fd = open_directory(profile)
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
