"""Use a fixture harness through the real browser round protocol."""

import os
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from drydock_agents.adapters.claude import ClaudeAdapter
from drydock_agents.core import profiles
from drydock_agents.core.browser.policy import browser_workspace, unsupported_browser


class DispatchAdapter(ClaudeAdapter):
    async def prepare_command(
        self, task, cwd, *, session_id=None, workspace_access=None, browser=None
    ):
        env = {}
        if browser is not None:
            workspace_access = browser_workspace(task, cwd, workspace_access, browser)
            if os.environ.get("FIXTURE_BROWSER_POLICY_FAIL"):
                raise unsupported_browser(task, "Fixture lacks browser policy")
            env = {
                "FIXTURE_BROWSER_LAUNCHER": str(browser.launcher),
                "FIXTURE_BROWSER_PROJECT": workspace_access.worktree,
            }
            workspace_access = workspace_access.model_copy(update={"test_argv": None})
        command, permissions = await super().prepare_command(
            task, cwd, session_id=session_id, workspace_access=workspace_access
        )
        return replace(
            command, env_overrides=(command.env_overrides or {}) | env
        ), permissions


def install():
    from drydock_agents.core.discovery import Backend
    from drydock_agents.interfaces import cli

    patch.object(
        profiles, "profile_root", lambda: Path(os.environ["FIXTURE_BROWSER_ACCOUNT"])
    ).start()
    cli.BACKENDS = {**cli.BACKENDS, "claude": Backend("claude", DispatchAdapter())}
