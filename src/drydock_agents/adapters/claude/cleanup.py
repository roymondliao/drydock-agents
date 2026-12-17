"""Remove expired Claude Code conversations from the dedicated worker profile.

Only names, identities, sizes and modification times are used. File contents are
never read. Inside a session directory only the known subdirectories are opened,
and everything else there is neither listed nor removed.
"""

from __future__ import annotations

import asyncio
import errno
import os
import re
import stat
from collections import Counter
from collections.abc import AsyncGenerator, Generator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import NamedTuple
from uuid import UUID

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
)

PROJECTS = "projects"
SESSION_DIRECTORIES = ("subagents", "tool-results", "mcp-tasks")

_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_MAIN_RE = re.compile(
    r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.jsonl"
)

type _Parts = tuple[str, ...]  # relative to the session directory


class _Identity(NamedTuple):
    device: int
    inode: int


class _Fingerprint(NamedTuple):
    device: int
    inode: int
    size: int
    mtime_ns: int


@dataclass(frozen=True)
class _Evidence:
    project: str
    project_id: _Identity
    session_id: _Identity | None  # None when there is no session directory
    directories: tuple[tuple[_Parts, _Identity], ...]
    files: tuple[tuple[_Parts, _Fingerprint], ...]
    main: _Fingerprint

    @property
    def fingerprints(self) -> tuple[_Fingerprint, ...]:
        return (self.main, *(fingerprint for _, fingerprint in self.files))

    def matches(self, current: _Evidence) -> bool:
        if self.session_id is None:
            # A new session directory matters only if it holds known data.
            current = replace(current, session_id=None)
        return self == current


@dataclass
class _Progress:
    total: int
    removed: int = 0
    removed_bytes: int = 0
    started: bool = False  # also true when only an empty directory was removed

    def add(self, fingerprint: _Fingerprint) -> None:
        self.started = True
        self.removed += 1
        self.removed_bytes += fingerprint.size

    def result(
        self, root: UUID, outcome: Outcome, reason: Reason | None = None
    ) -> GroupResult:
        return GroupResult(
            root,
            outcome,
            reason,
            removed_items=self.removed,
            remaining_items=self.total - self.removed,
            reported_bytes=self.removed_bytes,
        )


def _reason(
    exc: OSError | CleanupError,
    *,
    missing: Reason = Reason.SCAN_INCOMPLETE,
    other: Reason = Reason.SCAN_INCOMPLETE,
) -> Reason:
    if isinstance(exc, CleanupError):
        return exc.reason
    if isinstance(exc, FileNotFoundError):
        return missing
    if isinstance(exc, PermissionError):
        return Reason.PERMISSION_DENIED
    if exc.errno in (errno.ELOOP, errno.ENOTDIR):
        return Reason.UNRECOGNIZED
    return other


@contextmanager
def _closing(fd: int) -> Generator[int]:
    try:
        yield fd
    finally:
        os.close(fd)


def _check_owned(info: os.stat_result, parent: int) -> None:
    if info.st_uid != os.getuid() or info.st_dev != os.fstat(parent).st_dev:
        raise CleanupError(Reason.UNRECOGNIZED)


def _open_directory(name: str, parent: int) -> int:
    fd = os.open(name, _DIRECTORY, dir_fd=parent)
    try:
        _check_owned(os.fstat(fd), parent)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _identity(fd: int) -> _Identity:
    info = os.fstat(fd)
    return _Identity(info.st_dev, info.st_ino)


def _lstat(name: str, parent: int) -> os.stat_result:
    return os.stat(name, dir_fd=parent, follow_symlinks=False)


def _fingerprint(name: str, parent: int) -> _Fingerprint:
    info = _lstat(name, parent)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise CleanupError(Reason.UNRECOGNIZED)
    _check_owned(info, parent)
    return _Fingerprint(info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


async def _index_mains(profile: ProfileHandle) -> dict[UUID, list[str]]:
    """Map each conversation to its projects.

    One project that cannot be listed could hide a duplicate, so it fails the
    whole index.
    """
    found: dict[UUID, list[str]] = {}
    try:
        try:
            projects = _open_directory(PROJECTS, profile.fd)
        except FileNotFoundError:
            return found
        with _closing(projects):
            for project in sorted(os.listdir(projects)):
                await asyncio.sleep(0)
                if stat.S_ISREG(_lstat(project, projects).st_mode):
                    continue
                with _closing(_open_directory(project, projects)) as fd:
                    for name in os.listdir(fd):
                        if match := _MAIN_RE.fullmatch(name):
                            found.setdefault(UUID(match[1]), []).append(project)
    except OSError as exc:
        raise CleanupError(_reason(exc)) from exc
    return found


@contextmanager
def _open_project(profile: ProfileHandle, project: str) -> Generator[int]:
    with (
        _closing(_open_directory(PROJECTS, profile.fd)) as projects,
        _closing(_open_directory(project, projects)) as fd,
    ):
        yield fd


def _inspect(project_fd: int, project: str, root: UUID) -> _Evidence:
    directories: list[tuple[_Parts, _Identity]] = []
    files: list[tuple[_Parts, _Fingerprint]] = []

    def walk(fd: int, path: _Parts) -> None:
        directories.append((path, _identity(fd)))
        for name in os.listdir(fd):
            if stat.S_ISDIR(_lstat(name, fd).st_mode):
                with _closing(_open_directory(name, fd)) as child:
                    walk(child, (*path, name))
            else:
                files.append(((*path, name), _fingerprint(name, fd)))

    main = _fingerprint(f"{root}.jsonl", project_fd)
    session_id = None
    try:
        session = _open_directory(str(root), project_fd)
    except FileNotFoundError:
        pass
    else:
        with _closing(session):
            session_id = _identity(session)
            for name in SESSION_DIRECTORIES:
                try:
                    child = _open_directory(name, session)
                except FileNotFoundError:
                    continue
                with _closing(child):
                    walk(child, (name,))
    return _Evidence(
        project=project,
        project_id=_identity(project_fd),
        session_id=session_id,
        directories=tuple(sorted(directories)),
        files=tuple(sorted(files)),
        main=main,
    )


@contextmanager
def _descend(
    session: int, path: _Parts, identities: dict[_Parts, _Identity]
) -> Generator[int]:
    """Open an approved directory and verify every level on the way."""
    current = os.dup(session)
    try:
        for depth, name in enumerate(path, 1):
            child = _open_directory(name, current)
            os.close(current)
            current = child
            if _identity(current) != identities[path[:depth]]:
                raise CleanupError(Reason.CHANGED)
        yield current
    finally:
        os.close(current)


def _unlink(name: str, parent: int, approved: _Fingerprint) -> None:
    if _fingerprint(name, parent) != approved:
        raise CleanupError(Reason.CHANGED)
    os.unlink(name, dir_fd=parent)


def _rmdir(name: str, parent: int, approved: _Identity) -> bool:
    """Remove an empty directory. Return False when it still has entries."""
    info = _lstat(name, parent)
    if (info.st_dev, info.st_ino) != approved:
        raise CleanupError(Reason.CHANGED)
    try:
        os.rmdir(name, dir_fd=parent)
    except OSError as exc:
        if exc.errno in (errno.ENOTEMPTY, errno.EEXIST):
            return False
        raise
    return True


async def _remove(
    project_fd: int, root: UUID, evidence: _Evidence, progress: _Progress
) -> None:
    """Remove files, then empty directories, then the main file.

    Keeping the main file until the end lets a later scan find the rest. Control
    returns to the event loop only between removals, never inside a check.
    """
    if evidence.session_id is not None:
        identities = dict(evidence.directories)
        with _closing(_open_directory(str(root), project_fd)) as session:
            if _identity(session) != evidence.session_id:
                raise CleanupError(Reason.CHANGED)
            for path, fingerprint in sorted(
                evidence.files, key=lambda item: -len(item[0])
            ):
                with _descend(session, path[:-1], identities) as parent:
                    _unlink(path[-1], parent, fingerprint)
                progress.add(fingerprint)
                await asyncio.sleep(0)
            for path, identity in sorted(
                evidence.directories, key=lambda item: -len(item[0])
            ):
                with _descend(session, path[:-1], identities) as parent:
                    if not _rmdir(path[-1], parent, identity):
                        raise CleanupError(Reason.CHANGED)
                progress.started = True
                await asyncio.sleep(0)
            # A different allowlisted subtree may have appeared during deletion.
            # Leave the transcript for a later cleanup if that happened.
            for name in SESSION_DIRECTORIES:
                try:
                    _lstat(name, session)
                except FileNotFoundError:
                    continue
                raise CleanupError(Reason.CHANGED)
        # Unknown entries may remain. They keep the directory, not the main file.
        if _rmdir(str(root), project_fd, evidence.session_id):
            progress.started = True
    _unlink(f"{root}.jsonl", project_fd, evidence.main)
    progress.add(evidence.main)


async def _clean(
    profile: ProfileHandle,
    group: Candidate[_Evidence],
    projects: list[str],
    progress: _Progress,
) -> GroupResult:
    root, evidence = group.root, group.evidence

    def skipped(reason: Reason) -> GroupResult:
        return GroupResult(root, Outcome.SKIPPED, reason)

    if not projects:
        return skipped(Reason.MISSING)
    if len(projects) > 1:
        return skipped(Reason.CONFLICT)
    if projects != [evidence.project]:
        return skipped(Reason.CHANGED)
    verified = False
    try:
        with _open_project(profile, evidence.project) as project_fd:
            if not evidence.matches(_inspect(project_fd, evidence.project, root)):
                return skipped(Reason.CHANGED)
            verified = True
            await _remove(project_fd, root, evidence, progress)
    except (OSError, CleanupError) as exc:
        if progress.started:
            return progress.result(root, Outcome.FAILED, Reason.PARTIALLY_DELETED)
        reason = _reason(
            exc,
            missing=Reason.CHANGED,
            other=Reason.DELETE_FAILED if verified else Reason.SCAN_INCOMPLETE,
        )
        if verified and reason in (Reason.PERMISSION_DENIED, Reason.DELETE_FAILED):
            return progress.result(root, Outcome.FAILED, reason)
        return skipped(reason)
    return progress.result(root, Outcome.DELETED)


class ClaudeCleaner:
    """Clean conversation files directly. The claude executable is not needed."""

    async def scan(self, profile: ProfileHandle, window: Window) -> Plan[_Evidence]:
        groups: list[Candidate[_Evidence]] = []
        kept: Counter[Reason] = Counter()
        for root, projects in sorted((await _index_mains(profile)).items()):
            await asyncio.sleep(0)
            if len(projects) > 1:
                kept[Reason.CONFLICT] += 1
                continue
            try:
                with _open_project(profile, projects[0]) as project_fd:
                    # A recent main file settles the group. Its other files may
                    # be changing under a running worker, so leave them alone.
                    main = _fingerprint(f"{root}.jsonl", project_fd)
                    if not window.expired(main.mtime_ns):
                        kept[Reason.RECENT] += 1
                        continue
                    evidence = _inspect(project_fd, projects[0], root)
            except (OSError, CleanupError) as exc:
                kept[_reason(exc)] += 1
                continue
            latest_ns = max(item.mtime_ns for item in evidence.fingerprints)
            if not window.expired(latest_ns):
                kept[Reason.RECENT] += 1
                continue
            groups.append(
                Candidate(
                    root=root,
                    members=frozenset({root}),
                    latest_ns=latest_ns,
                    estimated_bytes=sum(item.size for item in evidence.fingerprints),
                    evidence=evidence,
                )
            )
        notices = [
            Notice(
                profile.key.backend,
                reason,
                groups=count,
                incomplete=reason is not Reason.RECENT,
            )
            for reason, count in sorted(kept.items())
        ]
        if groups:
            # Forked sessions can share file-history snapshots, so these always
            # stay and are not part of the estimate.
            notices.append(
                Notice(profile.key.backend, Reason.SHARED_DATA_KEPT, incomplete=False)
            )
        return Plan(profile.key, window, tuple(groups), tuple(notices))

    async def execute(
        self, profile: ProfileHandle, plan: Plan[_Evidence]
    ) -> AsyncGenerator[GroupResult]:
        if plan.profile != profile.key:
            raise CleanupError(Reason.PROFILE_CHANGED)
        mains = await _index_mains(profile)
        for group in plan.groups:
            progress = _Progress(total=len(group.evidence.fingerprints))
            try:
                result = await _clean(
                    profile, group, mains.get(group.root, []), progress
                )
            except asyncio.CancelledError:
                if progress.started:
                    yield progress.result(
                        group.root, Outcome.FAILED, Reason.INTERRUPTED
                    )
                raise
            yield result
