"""Use a delayed fixture worker in the live Codex host timing scenario."""

import os
import sys
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from drydock_agents.adapters.claude import ClaudeAdapter
from drydock_agents.core import profiles
from drydock_agents.core.discovery import Backend
from drydock_agents.interfaces import cli


class FixtureAdapter(ClaudeAdapter):
    async def prepare_command(self, task, cwd, *, session_id=None):
        return self.command(task, cwd, session_id=session_id)

    def command(self, task, cwd, *, session_id=None):
        command, metadata = super().command(task, cwd, session_id=session_id)
        script = Path(__file__).with_name("worker.py")
        return replace(
            command, argv=(sys.executable, str(script), *command.argv[1:])
        ), metadata


if __name__ == "__main__":
    account = Path(os.environ["DRY_WORKER_WORKSPACE_ROOT"]).parent / "fixture-account"
    account.mkdir(mode=0o700, exist_ok=True)
    worker_home = account / ".drydock-agents"
    worker_home.mkdir(mode=0o700, exist_ok=True)
    (worker_home / "claude").mkdir(mode=0o700, exist_ok=True)
    cli.BACKENDS = {**cli.BACKENDS, "claude": Backend("claude", FixtureAdapter())}
    with patch.object(profiles, "account_home", return_value=account):
        cli.main()
