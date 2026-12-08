"""Map Claude Code native result usage into normalized round and session scopes.

Measured (2026-12-08, Claude Code 2.1.337, three-round start/resume):
- ``usage`` is per-round. ``input_tokens``, ``cache_creation_input_tokens``,
  and ``cache_read_input_tokens`` are disjoint and sum to total input tokens.
- ``modelUsage`` entries and ``total_cost_usd`` are cumulative session totals.
- ``output_tokens`` includes reasoning tokens per the API definition and did
  not contradict the measured rounds.

Unverified:
- Multi-model rounds were not observed; ``modelUsage`` entries are summed
  across every model present in the mapping.
"""

import math

from drydock_agents.core.schemas import Usage, UsageCounts
from drydock_agents.core.usage import counts, total, usage


def _cost_usd(value: object) -> float | None:
    """Return a finite float cost, or None when absent or invalid."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        amount = float(value)
    except OverflowError:
        return None
    return amount if math.isfinite(amount) else None


def _session_usage(model_usage: object, total_cost_usd: object) -> UsageCounts | None:
    """Aggregate per-model session counts and optional reported total cost."""
    if not isinstance(model_usage, dict) or not model_usage:
        return None
    models: list[UsageCounts] = []
    for entry in model_usage.values():
        item = counts(
            total(
                entry,
                "inputTokens",
                "cacheCreationInputTokens",
                "cacheReadInputTokens",
            ),
            total(entry, "cacheReadInputTokens"),
            total(entry, "outputTokens"),
        )
        if item is None:
            return None
        models.append(item)
    return counts(
        sum(item.input_tokens for item in models),
        sum(item.cached_input_tokens for item in models),
        sum(item.output_tokens for item in models),
        cost_usd=_cost_usd(total_cost_usd),
    )


def native_usage(data: dict) -> Usage | None:
    """Map Claude Code's native JSON result into normalized round and session usage."""
    raw_round = data.get("usage")
    round_usage = counts(
        total(
            raw_round,
            "input_tokens",
            "cache_creation_input_tokens",
            "cache_read_input_tokens",
        ),
        total(raw_round, "cache_read_input_tokens"),
        total(raw_round, "output_tokens"),
    )
    session_usage = _session_usage(data.get("modelUsage"), data.get("total_cost_usd"))
    return usage(round=round_usage, session=session_usage)
