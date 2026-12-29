"""Open and lock existing worker profiles shared by dispatch and cleanup.

The flock lives on the profile directory itself, so there is no lock file to
remove or replace. Dispatch holds a shared lock and confirmed cleanup an
exclusive one. Native CLIs and older releases do not take part in this protocol.
"""

import asyncio
import errno
import fcntl
import os
from collections.abc import AsyncGenerator, Generator
from contextlib import ExitStack, asynccontextmanager, contextmanager
from pathlib import Path

from drydock_agents.core import profiles
from drydock_agents.core.cleanup import (
    CleanupError,
    ProfileHandle,
    ProfileKey,
    Reason,
)

RETRY_INTERVAL = 0.05
_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def _verify(path: Path, fd: int) -> None:
    """Require a private directory at path that is still the one behind fd."""
    if not os.path.samestat(profiles.private_directory(path), os.fstat(fd)):
        raise OSError(errno.ESTALE, "Worker profile directory was replaced")


@contextmanager
def _opened(path: Path, parent_fd: int | None = None) -> Generator[int]:
    name = path if parent_fd is None else path.name
    fd = os.open(name, _DIRECTORY, dir_fd=parent_fd)
    try:
        _verify(path, fd)
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _profile(path: Path) -> Generator[ProfileHandle]:
    with _opened(path.parent) as root_fd, _opened(path, root_fd) as fd:
        info = os.fstat(fd)
        yield ProfileHandle(path, fd, ProfileKey(path.name, info.st_dev, info.st_ino))


def _verify_current(profile: ProfileHandle) -> None:
    profiles.private_directory(profile.path.parent)
    _verify(profile.path, profile.fd)


def _try_lock(fd: int, operation: int) -> bool:
    try:
        fcntl.flock(fd, operation | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _unlock(fd: int) -> None:
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass  # Closing the descriptor releases the lock as well.


@asynccontextmanager
async def shared(path: Path) -> AsyncGenerator[ProfileHandle]:
    """Hold a dispatch lock. Wait for cleanup without blocking the event loop.

    The caller bounds the wait. An unusable or replaced profile raises OSError.
    """
    with _profile(path) as profile:
        while not _try_lock(profile.fd, fcntl.LOCK_SH):
            await asyncio.sleep(RETRY_INTERVAL)
        try:
            _verify_current(profile)
            yield profile
        finally:
            _unlock(profile.fd)


def _enter_profile(stack: ExitStack, backend: str) -> ProfileHandle:
    # Translate only failures to open. Errors raised by the caller's body must
    # pass through the context managers below unchanged.
    try:
        return stack.enter_context(_profile(profiles.profile_directory(backend)))
    except FileNotFoundError as exc:
        raise CleanupError(Reason.PROFILE_MISSING) from exc
    except (KeyError, OSError) as exc:
        raise CleanupError(Reason.PROFILE_UNAVAILABLE) from exc


class AccountProfiles:
    """Give cleanup access to the OS account's profiles. Never create one."""

    @asynccontextmanager
    async def open(self, backend: str) -> AsyncGenerator[ProfileHandle]:
        with ExitStack() as stack:
            yield _enter_profile(stack, backend)

    @asynccontextmanager
    async def exclusive(self, key: ProfileKey) -> AsyncGenerator[ProfileHandle]:
        """Lock the scanned profile, or fail at once when it is in use."""
        with ExitStack() as stack:
            profile = _enter_profile(stack, key.backend)
            if profile.key != key:
                raise CleanupError(Reason.PROFILE_CHANGED)
            try:
                locked = _try_lock(profile.fd, fcntl.LOCK_EX)
            except OSError as exc:
                raise CleanupError(Reason.LOCK_FAILED) from exc
            if not locked:
                raise CleanupError(Reason.PROFILE_BUSY)
            stack.callback(_unlock, profile.fd)
            try:
                _verify_current(profile)
            except OSError as exc:
                raise CleanupError(Reason.PROFILE_CHANGED) from exc
            yield profile
