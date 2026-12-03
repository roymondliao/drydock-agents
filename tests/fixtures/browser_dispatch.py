"""Use a fixture harness and deterministic driver through real browser rounds."""

import asyncio
import os
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from drydock_agents.adapters.claude import ClaudeAdapter
from drydock_agents.core import profiles
from drydock_agents.core.browser import round as round_module
from drydock_agents.core.browser.docker import DockerCleanupError, DockerError
from drydock_agents.core.browser.policy import browser_workspace, unsupported_browser


class DispatchDriver:
    def __init__(self, *_):
        pass

    async def prepare(self, *_):
        if os.environ.get("FIXTURE_BROWSER_PREPARE_FAIL"):
            raise DockerError("Fixture image is unavailable")

    async def run(self, name, snapshot, raw, argv, log):
        state = (snapshot / "page-state").read_text()
        log.write_text(f"{argv!r}\n{state}\n")
        if (snapshot / "block").exists():
            with log.open("a") as stream:
                stream.write("attempt active\n")
            await asyncio.Future()
        if state == "error":
            raise DockerError("Fixture container failed to attach")
        if state == "cleanup-error":
            raise DockerCleanupError("Fixture container removal could not be verified")
        with ZipFile(raw / "trace.zip", "w") as trace:
            trace.writestr("test.trace", state)
        return 0 if state == "ready" else 41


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
    if not os.environ.get("FIXTURE_BROWSER_REAL_DOCKER"):
        patch.object(round_module, "DockerDriver", DispatchDriver).start()
    cli.BACKENDS = {**cli.BACKENDS, "claude": Backend("claude", DispatchAdapter())}
