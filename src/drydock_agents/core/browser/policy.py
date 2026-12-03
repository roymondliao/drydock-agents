"""Validate the adapter's browser channel against effective native write grants."""

from pathlib import Path

from drydock_agents.core.browser.files import check_disjoint
from drydock_agents.core.browser.round import BrowserBinding, _temporary_roots
from drydock_agents.core.errors import WorkerError, diagnostic
from drydock_agents.core.schemas import TaskResult, WorkspaceAccess


def unsupported_browser(task: TaskResult, detail: str) -> WorkerError:
    return WorkerError(
        diagnostic(
            "browser_policy_unavailable",
            field="browser",
            backend=task.backend,
            layer="adapter",
            detail=detail,
        )
    )


def protect_browser_storage(
    task: TaskResult, binding: BrowserBinding, roots: tuple[Path, ...]
) -> None:
    try:
        check_disjoint(
            binding.launcher.parent.parent, tuple(root.resolve() for root in roots)
        )
    except (OSError, RuntimeError, ValueError) as exc:
        raise unsupported_browser(task, str(exc)) from exc


def browser_workspace(
    task: TaskResult, cwd: Path, access: WorkspaceAccess | None, binding: BrowserBinding
) -> WorkspaceAccess:
    if access is None or not access.test_argv:
        raise unsupported_browser(
            task, "A browser binding requires a worktree and test command."
        )
    if task.config_dir is None or not Path(task.config_dir).is_absolute():
        raise unsupported_browser(
            task, "A browser binding requires an absolute native profile."
        )
    channel = binding.launcher.parent
    if (
        not channel.is_absolute()
        or channel == channel.parent
        or binding.launcher.name != "request.sh"
        or binding.inbox != channel / "inbox"
        or binding.replies != channel / "replies"
    ):
        raise unsupported_browser(task, "Invalid browser channel layout.")
    try:
        if any(
            path.resolve(strict=True) != path
            for path in (binding.launcher, binding.inbox, binding.replies)
        ):
            raise ValueError("Browser paths must be real, absolute channel paths.")
        if (
            not binding.launcher.is_file()
            or not binding.inbox.is_dir()
            or not binding.replies.is_dir()
        ):
            raise ValueError("Browser channel files and directories are missing.")
    except (OSError, RuntimeError, ValueError) as exc:
        raise unsupported_browser(task, str(exc)) from exc
    protect_browser_storage(
        task,
        binding,
        (
            cwd,
            Path(access.worktree),
            *_temporary_roots(),
            *((Path(access.temp_dir),) if access.temp_dir else ()),
            *(Path(path) for path in access.runtime_dirs),
            Path(task.config_dir),
        ),
    )
    return access
