"""Map agy native result usage into normalized session counts.

Inferred (17 recorded agy 1.5.25 worker results from 2026-11-28 to 2026-12-08;
not verified against agy's internal logs):
- ``result.usage`` is inferred to be cumulative session totals because counts
  grow across turns within the same session.
- ``input_tokens`` is inferred to exclude ``cache_read_tokens`` because
  ``cache_read_tokens`` exceeds ``input_tokens``; total input is their sum.

Unverified:
- Whether ``output_tokens`` includes ``thinking_tokens``.
"""

from drydock_agents.core.schemas import Usage
from drydock_agents.core.usage import counts, total, usage


def native_usage(native: object) -> Usage | None:
    """Map agy result.usage into normalized session usage."""
    return usage(
        session=counts(
            total(native, "input_tokens", "cache_read_tokens"),
            total(native, "cache_read_tokens"),
            total(native, "output_tokens"),
        )
    )
