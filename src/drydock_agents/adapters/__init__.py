from drydock_agents.adapters.agy import AgyAdapter
from drydock_agents.adapters.claude import ClaudeAdapter
from drydock_agents.adapters.codex import CodexAdapter
from drydock_agents.core.discovery import Backend

BACKENDS = {
    "codex": Backend("codex", CodexAdapter()),
    "claude": Backend("claude", ClaudeAdapter()),
    "agy": Backend("agy", AgyAdapter()),
}
