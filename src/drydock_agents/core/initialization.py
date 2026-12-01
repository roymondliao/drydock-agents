"""Prepare a selected native profile from an explicitly interactive CLI."""

import asyncio
import subprocess
from collections.abc import Callable
from pathlib import Path

from drydock_agents.core.adapter import Adapter, Command
from drydock_agents.core.discovery import Discovery
from drydock_agents.core.errors import WorkerError
from drydock_agents.core.execution import command_environment
from drydock_agents.core.profiles import (
    profile_command,
    profile_diagnostic,
    select_profile,
)
from drydock_agents.core.schemas import TIMEOUT_SECONDS, Status, TaskResult


async def _check_setup(adapter: Adapter, task: TaskResult, cwd: Path) -> None:
    try:
        async with asyncio.timeout(15):
            await adapter.check_setup(task, cwd)
    except TimeoutError as exc:
        raise WorkerError(
            profile_diagnostic("worker_profile_authentication_unknown", task)
        ) from exc


def initialize_backend(
    discovery: Discovery, backend: str, confirm_login: Callable[[str], bool]
) -> None:
    adapter, executable = discovery.resolve(backend)
    task = TaskResult(
        backend=backend,
        executable=executable,
        host="cli",
        status=Status.PREPARING,
        effort="backend_default",
        web=False,
        timeout_s=TIMEOUT_SECONDS,
    )
    select_profile(task, create=True)
    assert task.config_dir is not None
    cwd = Path(task.config_dir)
    try:
        asyncio.run(_check_setup(adapter, task, cwd))
        return
    except WorkerError as exc:
        if exc.error.code != "authentication_failed":
            raise
    if not confirm_login(backend):
        return
    command = profile_command(Command((executable, *adapter.login_args), cwd), task)
    try:
        # The explicit CLI setup owns the terminal for this native login.
        result = subprocess.run(
            command.argv, cwd=cwd, env=command_environment(command), check=False
        )
    except OSError as exc:
        raise WorkerError(profile_diagnostic("init_login_failed", task)) from exc
    if result.returncode:
        raise WorkerError(profile_diagnostic("init_login_failed", task))
    asyncio.run(_check_setup(adapter, task, cwd))
