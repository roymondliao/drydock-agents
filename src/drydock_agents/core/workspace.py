import os
import stat
from pathlib import Path

from drydock_agents.core.errors import WorkerError, diagnostic


def create_workspace(root: Path, directory_name: str) -> Path:
    root = root.expanduser().absolute()
    try:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        _check_private(root)
        work = root / directory_name
        work.mkdir(mode=0o700)
        return work.resolve()
    except OSError as exc:
        raise WorkerError(diagnostic("workspace_unavailable", detail=str(exc))) from exc


def _check_private(directory: Path) -> None:
    info = directory.stat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise OSError(f"Expected an owner-only directory: {directory}")


def resume_workspace(root: Path, workspace: str) -> Path:
    try:
        root = root.expanduser().resolve(strict=True)
        work = Path(workspace).resolve(strict=True)
        if work.parent != root:
            raise OSError(f"Expected a direct child of {root}: {work}")
        _check_private(root)
        _check_private(work)
        if not os.access(work, os.X_OK):
            raise OSError(
                f"Workspace cannot be entered (search permission required): {work}"
            )
        return work
    except (OSError, RuntimeError) as exc:
        raise WorkerError(
            diagnostic(
                "resume_workspace_unavailable", field="workspace", detail=str(exc)
            )
        ) from exc
