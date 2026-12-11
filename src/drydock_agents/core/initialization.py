"""Prepare a selected native profile from an explicitly interactive CLI."""

import subprocess
from collections.abc import Callable
from pathlib import Path

from drydock_agents.adapters.agy.hooks import install_web_hook
from drydock_agents.core.adapter import Command
from drydock_agents.core.discovery import Discovery
from drydock_agents.core.errors import WorkerError
from drydock_agents.core.execution import command_environment
from drydock_agents.core.profiles import (
    profile_command,
    profile_diagnostic,
    select_profile,
)
from drydock_agents.core.schemas import TIMEOUT_SECONDS, Status, TaskResult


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
