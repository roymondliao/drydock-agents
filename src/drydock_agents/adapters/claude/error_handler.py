"""Claude's ordered rules for classifying native errors."""

from drydock_agents.core.error_rules import (
    UNVERIFIED,
    ErrorRule,
    NativeError,
    all_of,
    any_of,
    classify,
    contains,
    field_in,
    pattern,
    resuming,
)
from drydock_agents.core.errors import Diagnostic
from drydock_agents.core.schemas import TaskResult

RULES: tuple[ErrorRule, ...] = (
    ErrorRule(
        "authentication_failed",
        any_of(
            field_in("api_error", "no_credential", "authentication_failed"),
            field_in("api_error_status", 401),
            field_in("error_statuses", 401),
        ),
        source="Claude Code 2.1.337 JSON result: api_error no_credential "
        "(tests/fixtures/native/claude/not-logged-in.stdout); error records with "
        "status 401 "
        "(errors[] items and the error object)",
        layer="model_service",
    ),
    ErrorRule(
        "isolation_unavailable",
        all_of(
            contains("sandbox"),
            contains("unavailable", "required", "failed", "operation not permitted"),
        ),
        source=UNVERIFIED,
        layer="bash_sandbox",
    ),
    ErrorRule(
        "authentication_failed",
        pattern(
            r"\bAPI Error:\s*401\b|\bauthentication_error\b|\bnot logged in\b"
            r"|please run /login|\bfailed to authenticate\b"
        ),
        source="Claude Code 2.1.337 messages: 'Not logged in · Please run /login', "
        "'API Error: 401 Invalid API key · Please run /login', "
        "'Failed to authenticate. API Error: 401 ...', API body type authentication_error",
        layer="model_service",
    ),
    ErrorRule(
        "resume_session_unavailable",
        resuming(
            contains(
                "no conversation found",
                "no session found",
                "session not found",
                "could not find session",
                "unable to find session",
            )
        ),
        source=UNVERIFIED,
        field="session_id",
    ),
    ErrorRule(
        "model_unavailable",
        contains(
            "model not found",
            "model does not exist",
            "access to it",
            "access to model",
            "model is not available",
            "model_not_found",
            "invalid model",
        ),
        source=UNVERIFIED,
        layer="model_service",
    ),
    ErrorRule(
        "model_connection_failed",
        contains("failed to connect", "unable to connect", "econn", "network error"),
        source=UNVERIFIED,
        layer="model_service",
    ),
    ErrorRule(
        "unsupported_effort",
        all_of(
            contains("effort"),
            contains("invalid", "unsupported", "not supported", "unknown"),
        ),
        source=UNVERIFIED,
        field="effort",
    ),
)


def native_error(native: NativeError, task: TaskResult) -> Diagnostic:
    return classify(RULES, native, task)
