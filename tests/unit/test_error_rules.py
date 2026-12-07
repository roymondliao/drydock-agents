import pytest

from drydock_agents.core.error_rules import (
    UNVERIFIED,
    ErrorRule,
    NativeError,
    all_of,
    any_of,
    classify,
    contains,
    field_in,
    matches,
    pattern,
    resuming,
    starts_with,
)
from drydock_agents.core.errors import diagnostic
from drydock_agents.core.schemas import Status, TaskResult


@pytest.fixture
def task():
    return TaskResult(
        status=Status.RUNNING,
        backend="fixture",
        executable="/fixture/worker",
        model="requested-model",
        effort="high",
        web=False,
        timeout_s=900,
        host="fixture-host",
    )


def test_classify_first_matching_rule_wins(task):
    native = NativeError("Request rejected")
    rules = (
        ErrorRule("worker_failed", contains("absent"), source=UNVERIFIED),
        ErrorRule(
            "model_unavailable",
            contains("rejected"),
            source=UNVERIFIED,
            layer="model_service",
        ),
        ErrorRule("unsupported_effort", contains("rejected"), source=UNVERIFIED),
    )

    assert classify(rules, native, task) == diagnostic(
        "model_unavailable",
        detail=native.text,
        backend=task.backend,
        host=task.host,
        layer="model_service",
        field=None,
        value=None,
        model=task.model,
    )


@pytest.mark.parametrize(
    "rules",
    [(), (ErrorRule("model_unavailable", contains("absent"), source=UNVERIFIED),)],
)
def test_classify_no_matching_rule_returns_worker_failed(task, rules):
    native = NativeError("  Unrecognized failure\n")

    assert classify(rules, native, task) == diagnostic(
        "worker_failed",
        detail=native.text,
        backend=task.backend,
        host=task.host,
        layer="harness",
        field=None,
        value=None,
        model=task.model,
    )


@pytest.mark.parametrize(
    "field,expected_value",
    [("model", "requested-model"), ("effort", "high"), ("session_id", None)],
)
def test_classify_value_comes_from_requested_field(task, field, expected_value):
    rule = ErrorRule(
        "worker_failed", contains("failure"), source=UNVERIFIED, field=field
    )

    result = classify((rule,), NativeError("failure"), task)

    assert result.field == field
    assert result.value == expected_value
    assert result.model == task.model


def test_classify_can_omit_model_and_format_context(task):
    rule = ErrorRule(
        "configuration_invalid",
        contains("rejected"),
        source=UNVERIFIED,
        include_model=False,
        context={
            "reason": "the native settings were rejected",
            "setting": "the requested settings",
            "path": "/fixture/settings.toml",
        },
    )

    result = classify((rule,), NativeError("Settings rejected"), task)

    assert result.code == "configuration_invalid"
    assert result.model is None
    assert "the native settings were rejected" in result.message
    assert "the requested settings" in result.remedy
    assert "/fixture/settings.toml" in result.remedy


def test_classify_context_overrides_generated_arguments(task):
    rule = ErrorRule(
        "model_unavailable",
        contains("failure"),
        source=UNVERIFIED,
        field="model",
        context={
            "detail": "overridden detail",
            "backend": "context-backend",
            "host": "context-host",
            "layer": "context-layer",
            "field": "effort",
            "value": "context-value",
            "model": "context-model",
        },
    )

    assert classify((rule,), NativeError("failure"), task) == diagnostic(
        "model_unavailable", **rule.context
    )


@pytest.mark.parametrize(
    "text,expected",
    [("ECONNREFUSED", True), ("Request REJECTED", True), ("Other failure", False)],
)
def test_contains_matches_any_case_insensitive_substring(text, expected):
    assert contains("econn", "rejected")(NativeError(text)) is expected


@pytest.mark.parametrize(
    "text,expected",
    [
        ("FAILED TO START: worker", True),
        ("prefix failed to start: worker", False),
        (" failed to start: worker", False),
        ("\nfailed to start: worker", False),
    ],
)
def test_starts_with_only_matches_untrimmed_start(text, expected):
    assert starts_with("failed to start:")(NativeError(text)) is expected


@pytest.mark.parametrize(
    "text,expected",
    [("prefix REJECTED: 42 suffix", True), ("unrejected: 42", False), ("42", False)],
)
def test_pattern_searches_case_insensitively(text, expected):
    assert pattern(r"\brejected:\s*\d+\b")(NativeError(text)) is expected


@pytest.mark.parametrize(
    "fields,values,expected",
    [
        ({"kind": "rejected"}, ("missing", "rejected"), True),
        ({"kind": "other"}, ("rejected",), False),
        ({"kind": ("other", "rejected")}, ("rejected",), True),
        ({"kind": ("other",)}, ("rejected",), False),
        ({"kind": ()}, ("rejected",), False),
        ({"kind": 42}, (42,), True),
        ({"kind": None}, (None,), True),
        ({}, (None,), False),
        ({"kind": "REJECTED"}, ("rejected",), False),
        ({"kind": ["rejected"]}, ("rejected",), False),
    ],
)
def test_field_in_matches_scalars_or_tuple_elements(fields, values, expected):
    assert field_in("kind", *values)(NativeError("", fields)) is expected


@pytest.mark.parametrize(
    "text,expected_all,expected_any",
    [
        ("request rejected", True, True),
        ("request accepted", False, True),
        ("other failure", False, False),
    ],
)
def test_matchers_compose(text, expected_all, expected_any):
    native = NativeError(text)
    matchers = (contains("request"), contains("rejected"))

    assert all_of(*matchers)(native) is expected_all
    assert any_of(*matchers)(native) is expected_any


@pytest.mark.parametrize(
    "resume,text,expected",
    [(False, "missing", False), (True, "missing", True), (True, "other", False)],
)
def test_resuming_requires_resume_and_matching_condition(resume, text, expected):
    assert resuming(contains("missing"))(NativeError(text, resume=resume)) is expected


def test_matches_ignores_priority_and_checks_requested_code():
    native = NativeError("failure")
    rules = (
        ErrorRule("worker_failed", contains("failure"), source=UNVERIFIED),
        ErrorRule("model_unavailable", contains("absent"), source=UNVERIFIED),
        ErrorRule("model_unavailable", contains("failure"), source=UNVERIFIED),
        ErrorRule("unsupported_effort", contains("absent"), source=UNVERIFIED),
    )

    assert matches(rules, "model_unavailable", native)
    assert matches(tuple(reversed(rules)), "model_unavailable", native)
    assert not matches(rules, "unsupported_effort", native)
    assert not matches(rules, "configuration_invalid", native)
    assert not matches((), "worker_failed", native)
