"""Map Codex CLI turn.completed usage into normalized session counts.

Measured (2026-12-08, Codex CLI 0.174.0, three-round start/resume and rollout
comparison):
- ``turn.completed.usage`` reports cumulative session totals only; no per-round
  counts are emitted on stdout.
- ``input_tokens`` already includes ``cached_input_tokens``.
- ``output_tokens`` includes reasoning output tokens per the API definition and
  did not contradict the measured rounds.
"""

from drydock_agents.core.schemas import Usage
from drydock_agents.core.usage import counts, total, usage


def native_usage(native: object) -> Usage | None:
    """Map Codex turn.completed usage into normalized session usage."""
    return usage(
        session=counts(
            total(native, "input_tokens"),
            total(native, "cached_input_tokens"),
            total(native, "output_tokens"),
        )
    )
