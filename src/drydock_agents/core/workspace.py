import os
import stat
from pathlib import Path

from drydock_agents.core.errors import WorkerError, diagnostic


def create_workspace(root: Path, directory_name: str) -> Path:
    root = root.expanduser().absolute()
    try:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = root.stat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise WorkerError(
                diagnostic(
                    "workspace_unavailable",
                    detail=f"Expected an owner-only directory: {root}",
                )
            )
        work = root / directory_name
        work.mkdir(mode=0o700)
        return work.resolve()
    except OSError as exc:
        raise WorkerError(diagnostic("workspace_unavailable", detail=str(exc))) from exc
