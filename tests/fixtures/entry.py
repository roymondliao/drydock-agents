"""Use a delayed fixture worker in the live Codex host timing scenario."""

import os
import sys
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from drydock_agents.adapters.claude import ClaudeAdapter
from drydock_agents.core import profiles
from drydock_agents.core.adapter import reject_workspace_access
from drydock_agents.core.browser.policy import unsupported_browser
from drydock_agents.core.discovery import Backend
from drydock_agents.interfaces import cli


class FixtureAdapter(ClaudeAdapter):
    async def prepare_command(
        self, task, cwd, *, session_id=None, workspace_access=None, browser=None
    ):
        reject_workspace_access(task, workspace_access)
        return self.command(task, cwd, session_id=session_id, browser=browser)

    def command(
        self, task, cwd, *, session_id=None, workspace_access=None, browser=None
    ):
        if browser is not None:
            raise unsupported_browser(
                task, "The fixture worker has no native browser policy."
            )
        command, metadata = super().command(
            task, cwd, session_id=session_id, workspace_access=workspace_access
        )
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
