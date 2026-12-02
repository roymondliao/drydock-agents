import os
import stat
from pathlib import Path

from drydock_agents.core.errors import WorkerError, diagnostic
from drydock_agents.core.schemas import WorkspaceAccess


def _resolve_directory(value: str, field: str) -> str:
    try:
        directory = Path(value).resolve(strict=True)
        if not directory.is_dir():
            raise NotADirectoryError(f"Expected a directory: {directory}")
        resolved = str(directory)
        resolved.encode("utf-8")
    except (OSError, RuntimeError, UnicodeError) as exc:
        raise WorkerError(
            diagnostic(
                "invalid_input",
                field=f"workspace_access.{field}",
                reason="expected an existing directory with a UTF-8 path",
                detail=str(exc)
                .encode("utf-8", errors="backslashreplace")
                .decode("utf-8"),
            )
        ) from exc
    return resolved


def resolve_workspace_access(access: WorkspaceAccess) -> WorkspaceAccess:
    return WorkspaceAccess(
        worktree=_resolve_directory(access.worktree, "worktree"),
        temp_dir=_resolve_directory(access.temp_dir, "temp_dir")
        if access.temp_dir is not None
        else None,
        runtime_dirs=list(
            dict.fromkeys(
                _resolve_directory(path, f"runtime_dirs[{index}]")
                for index, path in enumerate(access.runtime_dirs)
            )
        ),
        test_argv=access.test_argv,
    )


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
