import pytest

from drydock_agents.adapters.agy.usage import native_usage as agy_usage
from drydock_agents.adapters.claude.usage import native_usage as claude_usage
from drydock_agents.adapters.codex.usage import native_usage as codex_usage
from drydock_agents.core.schemas import Usage, UsageCounts
from drydock_agents.core.usage import counts, total, usage

CLAUDE_ROUND = {
    "input_tokens": 4,
    "cache_creation_input_tokens": 120,
    "cache_read_input_tokens": 7339,
    "output_tokens": 78,
    "output_tokens_details": {"reasoning_tokens": 12},
    "service_tier": "standard",
}
CLAUDE_MODEL_USAGE = {
    "claude-sonnet-5-5": {
        "inputTokens": 10,
        "outputTokens": 235,
        "cacheReadInputTokens": 7339,
        "cacheCreationInputTokens": 14687,
        "thinkingTokens": 0,
        "costUSD": 0.0618519,
    }
}
CLAUDE_COST = 0.0618519
CLAUDE_RESULT = {
    "usage": CLAUDE_ROUND,
    "modelUsage": CLAUDE_MODEL_USAGE,
    "total_cost_usd": CLAUDE_COST,
}
CODEX_USAGE = {
    "input_tokens": 32736,
    "cached_input_tokens": 21504,
    "output_tokens": 88,
    "cache_write_input_tokens": 0,
    "reasoning_output_tokens": 27,
}
AGY_USAGE = {
    "input_tokens": 4440,
    "cache_read_tokens": 16345,
    "output_tokens": 148,
    "thinking_tokens": 130,
    "total_tokens": 4588,
}


def test_claude_usage_maps_round_and_session():
    result = claude_usage(CLAUDE_RESULT)
    assert result == Usage(
        round=UsageCounts(
            input_tokens=7463,
            cached_input_tokens=7339,
            output_tokens=78,
        ),
        session=UsageCounts(
            input_tokens=22036,
            cached_input_tokens=7339,
            output_tokens=235,
            cost_usd=CLAUDE_COST,
        ),
    )
    dumped = result.model_dump()
    assert "cost_usd" not in dumped["round"]
    assert dumped["session"]["cost_usd"] == CLAUDE_COST


def test_claude_usage_sums_multiple_models_in_session():
    result = claude_usage(
        {
            **CLAUDE_RESULT,
            "modelUsage": {
                **CLAUDE_MODEL_USAGE,
                "claude-haiku-4-5": {
                    "inputTokens": 1,
                    "outputTokens": 2,
                    "cacheReadInputTokens": 3,
                    "cacheCreationInputTokens": 4,
                },
            },
        }
    )
    assert result is not None
    assert result.session == UsageCounts(
        input_tokens=22044,
        cached_input_tokens=7342,
        output_tokens=237,
        cost_usd=CLAUDE_COST,
    )


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"usage": {"input_tokens": 4}},
        {"modelUsage": {}, "total_cost_usd": 1.5},
        {"modelUsage": {"claude-sonnet-5-5": {"inputTokens": 10}}},
        {"modelUsage": {"claude-sonnet-5-5": "invalid"}},
    ],
)
def test_claude_usage_returns_none_for_incomplete_or_invalid_scopes(payload):
    assert claude_usage(payload) is None


def test_claude_usage_handles_single_present_scope():
    round_only = claude_usage({"usage": CLAUDE_ROUND})
    assert round_only == Usage(
        round=UsageCounts(
            input_tokens=7463,
            cached_input_tokens=7339,
            output_tokens=78,
        ),
        session=None,
    )

    session_only = claude_usage({"modelUsage": CLAUDE_MODEL_USAGE})
    assert session_only == Usage(
        round=None,
        session=UsageCounts(
            input_tokens=22036,
            cached_input_tokens=7339,
            output_tokens=235,
        ),
    )
    assert "cost_usd" not in session_only.model_dump()["session"]


@pytest.mark.parametrize(
    "invalid_cost",
    [True, False, float("inf"), float("-inf"), float("nan"), 10**400],
)
def test_claude_usage_omits_invalid_cost(invalid_cost):
    result = claude_usage({**CLAUDE_RESULT, "total_cost_usd": invalid_cost})
    assert result == Usage(
        round=UsageCounts(
            input_tokens=7463,
            cached_input_tokens=7339,
            output_tokens=78,
        ),
        session=UsageCounts(
            input_tokens=22036,
            cached_input_tokens=7339,
            output_tokens=235,
        ),
    )
    dumped = result.model_dump()
    assert "cost_usd" not in dumped["round"]
    assert "cost_usd" not in dumped["session"]


def test_codex_usage_maps_session_only():
    result = codex_usage(CODEX_USAGE)
    assert result == Usage(
        round=None,
        session=UsageCounts(
            input_tokens=32736,
            cached_input_tokens=21504,
            output_tokens=88,
        ),
    )


def test_agy_usage_maps_session_only():
    result = agy_usage(AGY_USAGE)
    assert result == Usage(
        round=None,
        session=UsageCounts(
            input_tokens=20785,
            cached_input_tokens=16345,
            output_tokens=148,
        ),
    )


@pytest.mark.parametrize("mapper", [codex_usage, agy_usage])
@pytest.mark.parametrize(
    "native",
    [
        None,
        "invalid",
        [],
        {},
        {"input_tokens": 10, "output_tokens": 5},
    ],
)
def test_codex_and_agy_usage_return_none_for_invalid_inputs(mapper, native):
    assert mapper(native) is None


@pytest.mark.parametrize("bad_value", [None, "7", 7.0, True, [7]])
def test_total_rejects_non_integer_and_boolean_values(bad_value):
    assert total({"a": 3, "b": bad_value}, "a", "b") is None


def test_total_sums_integer_values_and_rejects_non_dict():
    assert total({"a": 3, "b": 7}, "a", "b") == 10
    assert total("not-a-dict", "a", "b") is None


def test_counts_and_usage_helpers():
    assert counts(None, 0, 0) is None
    assert counts(0, None, 0) is None
    assert counts(0, 0, None) is None
    assert counts(0, 0, 0) == UsageCounts(
        input_tokens=0,
        cached_input_tokens=0,
        output_tokens=0,
    )
    assert usage() is None
