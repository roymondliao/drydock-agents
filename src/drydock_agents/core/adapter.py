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


class Adapter(Protocol):
    def command(
        self, task: TaskResult, cwd: Path, *, session_id: str | None = None
    ) -> tuple[Command, dict]: ...

    def parse(self, output: Output, task: TaskResult) -> WorkerResult: ...
