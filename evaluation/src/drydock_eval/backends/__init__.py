def later(old, new):
    from datetime import datetime
    import re

    pattern = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)"
    return (
        all(re.fullmatch(pattern, v) for v in (old, new))
        and datetime.fromisoformat(new).timestamp()
        > datetime.fromisoformat(old).timestamp()
    )


def trial_usage(harness, raw, mode):
    from ..doctor import load_backend
    from ..measure import Usage

    backend = load_backend(harness)
    if harness == "claude":
        return backend.trial_usage(raw, mode)
    normalized = backend.normalize_usage(raw, scope="session", fresh_single_turn=True)
    return Usage(
        normalized.input_tokens,
        normalized.cached_input_tokens,
        normalized.output_tokens,
        normalized.source,
        normalized.precision,
        harness if mode == "native" else "drydock",
        missing_reason=None if normalized.status == "ok" else normalized.status,
    )
