"""File boundaries for browser channels and host test artifacts."""

import os
import stat
import sys
from contextlib import contextmanager
from pathlib import Path

DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
READ_FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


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


@contextmanager
def _opened(fd: int):
    try:
        yield
    finally:
        os.close(fd)


def artifact_paths(root: Path) -> list[str]:
    def list_files(directory: int, path: Path, mount: int) -> list[str]:
        found = []
        for name in sorted(os.listdir(directory)):
            try:
                name.encode("utf-8")
                info = os.stat(name, dir_fd=directory, follow_symlinks=False)
                if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                    continue
                child = os.open(name, READ_FILE, dir_fd=directory)
            except OSError, UnicodeError:
                continue
            with _opened(child):
                info = os.fstat(child)
                if mount_identity(child) != mount:
                    continue
                entry = path / name
                if stat.S_ISDIR(info.st_mode):
                    found.extend(list_files(child, entry, mount))
                elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                    found.append(str(entry))
        return found

    try:
        directory = open_directory(root)
    except FileNotFoundError, NotADirectoryError:
        return []
    with _opened(directory):
        return list_files(directory, root, mount_identity(directory))


def check_disjoint(path: Path, roots: tuple[Path, ...]) -> None:
    if any(path.is_relative_to(root) or root.is_relative_to(path) for root in roots):
        raise ValueError(
            f"Browser storage overlaps a caller or temporary directory: {path}"
        )
