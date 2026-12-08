"""Codex's ordered rules for classifying native errors."""

from drydock_agents.core.error_rules import (
    UNVERIFIED,
    ErrorRule,
    NativeError,
    all_of,
    classify,
    contains,
    pattern,
)
from drydock_agents.core.errors import Diagnostic
from drydock_agents.core.schemas import TaskResult

RULES: tuple[ErrorRule, ...] = (
    ErrorRule(
        "resume_session_unavailable",
        contains("no rollout found", "thread not found", "session not found"),
        source=UNVERIFIED,
        field="session_id",
    ),
    ErrorRule(
        "authentication_failed",
        pattern(
            r"\b401 Unauthorized\b|\bnot signed in\b|\bcodex login\b"
            r"|\bno codex credentials were found\b"
        ),
        source="Codex CLI 0.174.0 messages: turn.failed 'unexpected status 401 "
        "Unauthorized: ...' (tests/fixtures/native/codex/not-logged-in.stdout), "
        "'Not signed in. Please run 'codex login' ...', 'no Codex credentials were found'",
    ),
    ErrorRule(
        "isolation_unavailable",
        all_of(contains("sandbox"), contains("failed", "not permitted", "unavailable")),
        source=UNVERIFIED,
    ),
    ErrorRule(
        "unsupported_effort",
        all_of(
            contains(
                "reasoning_effort",
                "reasoning effort",
                "reasoning.effort",
                "reasoningeffortparam",
            ),
            contains("invalid", "unsupported", "not supported", "unknown"),
        ),
        source=UNVERIFIED,
        field="effort",
    ),
    ErrorRule(
        "model_unavailable",
        all_of(
            contains("model"),
            contains(
                "unsupported",
                "not supported",
                "not found",
                "model_not_found",
                "invalid model",
            ),
        ),
        source=UNVERIFIED,
        field="model",
    ),
    ErrorRule(
        "configuration_invalid",
        all_of(contains("config"), contains("invalid", "error", "failed")),
        source=UNVERIFIED,
        include_model=False,
        context={
            "reason": "the harness rejected its native settings",
            "setting": "the native settings and the requested model/effort",
            "path": "Codex config.toml",
        },
    ),
    ErrorRule(
        "model_connection_failed",
        contains(
            "error sending request",
            "failed to connect",
            "connection refused",
            "dns error",
            "network error",
        ),
        source=UNVERIFIED,
    ),
)


def native_error(native: NativeError, task: TaskResult) -> Diagnostic:
    return classify(RULES, native, task)
