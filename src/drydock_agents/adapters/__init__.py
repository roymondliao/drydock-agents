from drydock_agents.adapters.claude import ClaudeAdapter
from drydock_agents.core.discovery import Backend

BACKENDS = {
    "codex": Backend("codex"),
    "claude": Backend("claude", ClaudeAdapter()),
    "agy": Backend("agy"),
}
