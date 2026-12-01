from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from drydock_agents.core.errors import Diagnostic
from drydock_agents.core.schemas import TaskResult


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
    usage: dict | None = None
    error: Diagnostic | None = None
    warnings: tuple[Diagnostic, ...] = ()
    candidate_response: object = None


class Adapter(Protocol):
    @property
    def login_args(self) -> tuple[str, ...]: ...

    async def check_setup(self, task: TaskResult, cwd: Path) -> None: ...

    def command(
        self, task: TaskResult, cwd: Path, *, session_id: str | None = None
    ) -> tuple[Command, dict]: ...

    async def prepare_command(
        self, task: TaskResult, cwd: Path, *, session_id: str | None = None
    ) -> tuple[Command, dict]:
        return self.command(task, cwd, session_id=session_id)

    def parse(self, output: Output, task: TaskResult) -> WorkerResult: ...
