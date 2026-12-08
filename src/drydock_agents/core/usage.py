"""Shared helpers for building normalized usage scopes from native counts."""

from drydock_agents.core.schemas import Usage, UsageCounts


def total(source: object, *keys: str) -> int | None:
    """Sum integer values for every key in source, or return None if any is invalid."""
    if not isinstance(source, dict):
        return None
    amount = 0
    for key in keys:
        value = source.get(key)
        if not isinstance(value, int) or isinstance(value, bool):
            return None
        amount += value
    return amount


def counts(
    input_tokens: int | None,
    cached_input_tokens: int | None,
    output_tokens: int | None,
    cost_usd: float | None = None,
) -> UsageCounts | None:
    """Build UsageCounts only when all three token counts are present."""
    if input_tokens is None or cached_input_tokens is None or output_tokens is None:
        return None
    return UsageCounts(
        input_tokens=input_tokens,
        cached_input_tokens=cached_input_tokens,
        output_tokens=output_tokens,
        cost_usd=cost_usd,
    )


def usage(
    *,
    round: UsageCounts | None = None,
    session: UsageCounts | None = None,
) -> Usage | None:
    """Build Usage when at least one scope has counts, otherwise return None."""
    if round is None and session is None:
        return None
    return Usage(round=round, session=session)
