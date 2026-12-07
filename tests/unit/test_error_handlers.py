import pytest

from drydock_agents.adapters.agy.error_handler import RULES as AGY_RULES
from drydock_agents.adapters.claude.error_handler import RULES as CLAUDE_RULES
from drydock_agents.adapters.codex.error_handler import RULES as CODEX_RULES
from drydock_agents.core.error_rules import UNVERIFIED
from drydock_agents.core.errors import _MESSAGES


@pytest.mark.parametrize(
    "rule",
    [
        pytest.param(rule, id=f"{backend}-{index}-{rule.code}")
        for backend, rules in (
            ("claude", CLAUDE_RULES),
            ("codex", CODEX_RULES),
            ("agy", AGY_RULES),
        )
        for index, rule in enumerate(rules)
    ],
)
def test_rule_has_known_code_and_documented_source(rule):
    assert rule.code in _MESSAGES
    assert rule.source.strip()
    if rule.code == "authentication_failed":
        assert rule.source != UNVERIFIED
