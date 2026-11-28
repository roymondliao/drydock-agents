"""Use a delayed fixture worker in the live Codex host timing scenario."""

import sys
from dataclasses import replace
from pathlib import Path

from drydock_agents.adapters.claude import ClaudeAdapter
from drydock_agents.core.discovery import Backend
from drydock_agents.interfaces import cli


class FixtureAdapter(ClaudeAdapter):
    def command(self, task, cwd, *, session_id=None):
        command, metadata = super().command(task, cwd, session_id=session_id)
        script = Path(__file__).with_name("worker.py")
        return replace(
            command, argv=(sys.executable, str(script), *command.argv[1:])
        ), metadata


if __name__ == "__main__":
    cli.BACKENDS = {**cli.BACKENDS, "claude": Backend("claude", FixtureAdapter())}
    cli.main()
