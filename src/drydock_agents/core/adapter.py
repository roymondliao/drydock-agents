from asyncio import StreamReader, StreamWriter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from drydock_agents.core.errors import Diagnostic, WorkerError, diagnostic
from drydock_agents.core.schemas import TaskResult, Usage, WorkspaceAccess

if TYPE_CHECKING:
    from drydock_agents.core.browser import BrowserBinding


@dataclass(frozen=True)
class Command:
    argv: tuple[str, ...]
    cwd: Path
    env_overrides: dict[str, str] | None = None
    encode_input: Callable[[str], str] | None = None
    accept_input: Callable[[bytes], bool] | None = None
    session_file: tuple[str, str] | None = None
    env_remove: frozenset[str] = frozenset()
    session_file_index: int | None = None
    exchange_input: Callable[[StreamReader, StreamWriter], Awaitable[bytes]] | None = (
        None
    )


@dataclass(frozen=True)
class Output:
    stdout: bytes
    stderr: bytes
    returncode: int


@dataclass(frozen=True)
class WorkerResult:
    response: str | None = None
    session_id: str | None = None
    model: str | None = None
    usage: Usage | None = None
    error: Diagnostic | None = None
    warnings: tuple[Diagnostic, ...] = ()
    candidate_response: object = None


class Adapter(Protocol):
    @property
    def login_args(self) -> tuple[str, ...]: ...

    @property
    def login_status_args(self) -> tuple[str, ...]:
        """Native command that exits 0 when signed in and 1 when not."""
        ...

    def command(
        self, task: TaskResult, cwd: Path, *, session_id: str | None = None
    ) -> tuple[Command, dict]: ...

    async def prepare_command(
        self,
        task: TaskResult,
        cwd: Path,
        *,
        session_id: str | None = None,
        workspace_access: WorkspaceAccess | None = None,
        browser: BrowserBinding | None = None,
    ) -> tuple[Command, dict]:
        if browser is not None:
            from drydock_agents.core.browser.policy import unsupported_browser

            raise unsupported_browser(task, "This adapter has no browser policy.")
        reject_workspace_access(task, workspace_access)
        return self.command(task, cwd, session_id=session_id)

    def parse(
        self, output: Output, task: TaskResult, *, resume: bool = False
    ) -> WorkerResult: ...


def reject_workspace_access(
    task: TaskResult, workspace_access: WorkspaceAccess | None
) -> None:
    if workspace_access is not None:
        raise unsupported_workspace_access(
            task, "Per-round workspace access is not implemented for this adapter."
        )


def unsupported_workspace_access(
    task: TaskResult, detail: str, *, field: str = "workspace_access"
) -> WorkerError:
    return WorkerError(
        diagnostic(
            "workspace_access_unsupported",
            backend=task.backend,
            field=field,
            layer="adapter",
            detail=detail,
        )
    )
