"""Host-side file boundaries for snapshots, channels and persisted artifacts."""

import asyncio
import os
import stat
import sys
from pathlib import Path
from threading import Event

from drydock_agents.core.execution import _await_cleanup

DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
READ_FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
# Git metadata and common host-local credentials are not project test inputs.
PRIVATE_NAMES = {
    ".git",
    ".aws",
    ".azure",
    ".codex",
    ".claude",
    ".gemini",
    ".docker",
    ".drydock-agents",
    ".gnupg",
    ".kube",
    ".netrc",
    ".npmrc",
    ".ssh",
}


def open_directory(path: Path) -> int:
    """Open a resolved path without following any symlink during traversal."""
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("Expected a resolved absolute directory")
    fd = os.open(path.anchor, DIRECTORY)
    try:
        for name in path.parts[1:]:
            child = os.open(name, DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def mount_identity(fd: int) -> int:
    if sys.platform == "linux":
        # Device numbers alone miss bind mounts from the same filesystem.
        for line in Path(f"/proc/self/fdinfo/{fd}").read_text().splitlines():
            if line.startswith("mnt_id:"):
                return int(line.split()[1])
        raise OSError("Could not identify the source mount")
    return os.fstat(fd).st_dev


def protected_name(name: str) -> bool:
    name = name.casefold()
    return name in PRIVATE_NAMES or name == ".env" or name.startswith(".env.")


def _copy_tree(
    source: int, target: Path, mount: int, stop: Event, *, artifacts: bool
) -> list[Path]:
    copied = []
    # os.listdir returns names relative to the already-open directory.
    for name in sorted(os.listdir(source)):
        if stop.is_set():
            break
        if not artifacts and protected_name(name):
            continue
        try:
            name.encode("utf-8")
        except UnicodeEncodeError as exc:
            if artifacts:
                continue
            raise ValueError("Snapshot contains a non-UTF-8 filename") from exc
        info = os.stat(name, dir_fd=source, follow_symlinks=False)
        directory = stat.S_ISDIR(info.st_mode)
        if not directory and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
            if artifacts:
                continue
            raise ValueError(f"Unsupported snapshot entry: {name!r}")
        opened = os.open(name, DIRECTORY if directory else READ_FILE, dir_fd=source)
        try:
            info = os.fstat(opened)
            if mount_identity(opened) != mount:
                if artifacts:
                    continue
                raise ValueError(f"Snapshot crosses a mount: {name!r}")
            destination = target / name
            if directory:
                destination.mkdir(mode=0o755 if not artifacts else 0o700)
                if not artifacts:
                    destination.chmod(0o755)
                copied.extend(
                    _copy_tree(opened, destination, mount, stop, artifacts=artifacts)
                )
            elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                if not artifacts:
                    raise ValueError(f"Unsupported snapshot entry: {name!r}")
            else:
                with (
                    os.fdopen(os.dup(opened), "rb") as reader,
                    destination.open("xb") as writer,
                ):
                    while not stop.is_set() and (chunk := reader.read(128 * 1024)):
                        writer.write(chunk)
                destination.chmod(
                    0o600 if artifacts else (0o755 if info.st_mode & 0o111 else 0o644)
                )
                if artifacts:
                    copied.append(destination)
        finally:
            os.close(opened)
    return copied


async def copy_tree(
    source: int, target: Path, *, artifacts: bool = False
) -> list[Path]:
    stop = Event()
    copier = asyncio.create_task(
        asyncio.to_thread(
            _copy_tree,
            source,
            target,
            mount_identity(source),
            stop,
            artifacts=artifacts,
        )
    )
    try:
        return await asyncio.shield(copier)
    except asyncio.CancelledError:
        stop.set()
        await _await_cleanup(copier)
        raise


def check_disjoint(path: Path, roots: tuple[Path, ...]) -> None:
    if any(path.is_relative_to(root) or root.is_relative_to(path) for root in roots):
        raise ValueError(
            f"Browser storage overlaps a caller or temporary directory: {path}"
        )
