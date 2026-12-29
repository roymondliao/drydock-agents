"""Prepare a selected native profile from an explicitly interactive CLI."""

import asyncio
import subprocess
from collections.abc import Callable
from pathlib import Path

from drydock_agents.adapters.agy.hooks import install_web_hook
from drydock_agents.core.adapter import Command
from drydock_agents.core.discovery import Discovery
from drydock_agents.core.errors import WorkerError
from drydock_agents.core.execution import command_environment, run_process
from drydock_agents.core.profiles import (
    profile_command,
    profile_diagnostic,
    select_profile,
)
from drydock_agents.core.schemas import TIMEOUT_SECONDS, Status, TaskResult

LOGIN_STATUS_SECONDS = 30


def _setup_task(backend: str, executable: str) -> TaskResult:
    return TaskResult(
        backend=backend,
        executable=executable,
        host="cli",
        status=Status.PREPARING,
        effort="backend_default",
        web=False,
        timeout_s=TIMEOUT_SECONDS,
    )


async def signed_in(discovery: Discovery, backend: str) -> bool | None:
    """Ask the native CLI about the dedicated profile; None means no clear answer."""
    adapter, executable = discovery.resolve(backend)
    task = _setup_task(backend, executable)
    select_profile(task)
    assert task.config_dir is not None
    command = Command((executable, *adapter.login_status_args), Path(task.config_dir))
    try:
        async with asyncio.timeout(LOGIN_STATUS_SECONDS):
            # The output may name the account, so only the exit code is used.
            output = await run_process(profile_command(command, task))
    except OSError, TimeoutError:
        return None
    return {0: True, 1: False}.get(output.returncode)


def initialize_backend(
    discovery: Discovery, backend: str, confirm_login: Callable[[str], bool]
) -> None:
    adapter, executable = discovery.resolve(backend)
    task = _setup_task(backend, executable)
    select_profile(task, create=True)
    assert task.config_dir is not None
    cwd = Path(task.config_dir)
    if backend == "agy":
        install_web_hook(cwd)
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
