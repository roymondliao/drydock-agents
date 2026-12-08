from drydock_agents.core.error_rules import (
    UNVERIFIED,
    ErrorRule,
    NativeError,
    all_of,
    any_of,
    classify,
    contains,
    matches,
    pattern,
    starts_with,
)
from drydock_agents.core.errors import Diagnostic, native_error_text
from drydock_agents.core.schemas import TaskResult

RULES: tuple[ErrorRule, ...] = (
    ErrorRule(
        "agy_profile_unavailable",
        all_of(
            starts_with("failed to start: open "),
            contains("operation not permitted", "permission denied"),
        ),
        source=UNVERIFIED,
    ),
    ErrorRule(
        "resume_session_unavailable",
        all_of(
            contains("conversation"),
            contains(
                "not found", "failed to resume", "failed to load", "does not exist"
            ),
        ),
        source=UNVERIFIED,
        field="session_id",
    ),
    ErrorRule(
        "unsupported_effort",
        any_of(
            contains("invalid --effort"),
            all_of(contains("effort"), contains("does not support", "conflict")),
        ),
        source=UNVERIFIED,
        field="effort",
    ),
    ErrorRule(
        "model_unavailable",
        contains("invalid model selection"),
        source=UNVERIFIED,
        field="model",
    ),
    ErrorRule(
        "authentication_failed",
        pattern(
            r"\bauthentication required\b|\bauthentication failed\b|\bnot authenticated\b"
        ),
        source="agy 1.5.25 messages: stderr 'Error: authentication required. Run 'agy' "
        "to log in, then retry.', result error 'authentication failed or timed out' "
        "(tests/fixtures/native/agy/), 'shared CLI server is not authenticated'",
    ),
    ErrorRule(
        "isolation_unavailable",
        all_of(
            contains("sandbox"),
            contains("failed to initialize", "failed to start", "unavailable"),
        ),
        source=UNVERIFIED,
    ),
    ErrorRule(
        "worker_start_failed",
        starts_with("failed to start:"),
        source=UNVERIFIED,
    ),
)


def native_error(native: NativeError, task: TaskResult) -> Diagnostic:
    return classify(RULES, native, task)


def auth_failure(text: str) -> bool:
    return matches(RULES, "authentication_failed", NativeError(text))


def failure_detail(native_error: object, stderr: str) -> str:
    native_error = native_error_text(native_error) or ""
    for line in reversed(native_error.splitlines() + stderr.splitlines()):
        if (position := line.lower().find("failed to start:")) != -1:
            return line[position:].strip()
    return "\n".join(dict.fromkeys(filter(None, (native_error, stderr))))
