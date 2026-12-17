from collections.abc import Callable, Mapping
from typing import Any

from drydock_agents.adapters.agy import AgyAdapter
from drydock_agents.adapters.agy.cleanup import AgyCleaner
from drydock_agents.adapters.claude import ClaudeAdapter
from drydock_agents.adapters.claude.cleanup import ClaudeCleaner
from drydock_agents.adapters.codex import CodexAdapter
from drydock_agents.adapters.codex.cleanup import CodexCleaner
from drydock_agents.core.cleanup import Cleaner
from drydock_agents.core.discovery import Backend, Discovery

BACKENDS = {
    "codex": Backend("codex", CodexAdapter()),
    "claude": Backend("claude", ClaudeAdapter()),
    "agy": Backend("agy", AgyAdapter()),
}


def _executable(backend: str) -> str:
    # Without an enabled list, so that a disabled worker can still be cleaned.
    return Discovery(BACKENDS).resolve(backend)[1]


# Cleanup calls each factory on its own. One missing CLI does not affect the others.
CLEANERS: Mapping[str, Callable[[], Cleaner[Any]]] = {
    "codex": lambda: CodexCleaner(_executable("codex")),
    "claude": ClaudeCleaner,  # works on files and needs no executable
    "agy": lambda: AgyCleaner(_executable("agy")),
}
