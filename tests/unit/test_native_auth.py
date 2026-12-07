import json
from pathlib import Path

import pytest

from drydock_agents.adapters.agy import AgyAdapter
from drydock_agents.adapters.claude import ClaudeAdapter
from drydock_agents.adapters.codex import CodexAdapter
from drydock_agents.core.adapter import Output
from drydock_agents.core.schemas import Status, TaskResult

ADAPTERS = {
    "claude": ClaudeAdapter(),
    "codex": CodexAdapter(),
    "agy": AgyAdapter(),
}
FIXTURES = Path(__file__).parents[1] / "fixtures" / "native"


def _task(backend):
    return TaskResult(
        status=Status.RUNNING,
        backend=backend,
        executable=f"/fixture/{backend}",
        effort="backend_default",
        web=False,
        timeout_s=900,
        host="fixture",
    )


def _parse_text_error(backend, text):
    if backend == "agy":
        event = {"event": "result", "result": {"status": "ERROR", "error": text}}
        output = Output(json.dumps(event).encode(), b"", 1)
    else:
        output = Output(b"", text.encode(), 1)
    return ADAPTERS[backend].parse(output, _task(backend))


def _parse_claude_fields(fields):
    data = {
        "type": "result",
        "is_error": True,
        "result": "Request rejected",
        **fields,
    }
    return ClaudeAdapter().parse(
        Output(json.dumps(data).encode(), b"", 1), _task("claude")
    )


@pytest.mark.parametrize("backend", ADAPTERS)
def test_recorded_native_login_failure_is_authentication_failed(backend):
    output = Output(
        (FIXTURES / backend / "not-logged-in.stdout").read_bytes(),
        (FIXTURES / backend / "not-logged-in.stderr").read_bytes(),
        1,
    )

    result = ADAPTERS[backend].parse(output, _task(backend))

    assert result.error is not None
    assert result.error.code == "authentication_failed"


def test_claude_recorded_login_failure_with_unrelated_stderr():
    warning = (
        "Warning: no stdin data received in 3s, proceeding without it. "
        "If piping from a slow command, redirect stdin explicitly: "
        "< /dev/null to skip, or wait longer."
    )
    output = Output(
        (FIXTURES / "claude" / "not-logged-in.stdout").read_bytes(),
        warning.encode(),
        1,
    )

    result = ClaudeAdapter().parse(output, _task("claude"))

    assert result.error is not None
    assert result.error.code == "authentication_failed"
    assert result.error.layer == "model_service"


@pytest.mark.parametrize(
    "fields",
    [
        {"api_error": "authentication_failed"},
        {"api_error": "no_credential"},
        {"api_error_status": 401},
        {"errors": [{"status": 401, "message": "Request was rejected"}]},
        {"error": {"status": 401, "message": "Request was rejected"}},
    ],
    ids=("authentication_failed", "no_credential", "status", "errors", "error"),
)
def test_claude_structured_auth_fields_override_unrelated_text(fields):
    result = _parse_claude_fields(fields)

    assert result.error is not None
    assert result.error.code == "authentication_failed"


@pytest.mark.parametrize(
    "fields", [{"api_error": "rate_limit"}, {"api_error_status": 429}]
)
def test_claude_other_api_errors_are_not_authentication_failed(fields):
    result = _parse_claude_fields(fields)

    assert result.error is not None
    assert result.error.code != "authentication_failed"


@pytest.mark.parametrize(
    "backend,text",
    [
        ("claude", "Failed to authenticate."),
        ("codex", "Not signed in. Please run 'codex login' to sign in with ChatGPT"),
        ("codex", "no Codex credentials were found"),
        (
            "codex",
            "Run codex login or provide an API key through a supported auth env var.",
        ),
    ],
)
def test_native_auth_messages_are_authentication_failed(backend, text):
    result = _parse_text_error(backend, text)

    assert result.error is not None
    assert result.error.code == "authentication_failed"


def test_agy_recorded_login_failure_without_stderr():
    output = Output((FIXTURES / "agy" / "not-logged-in.stdout").read_bytes(), b"", 1)

    result = AgyAdapter().parse(output, _task("agy"))

    assert result.error is not None
    assert result.error.code == "authentication_failed"


@pytest.mark.parametrize("backend", ADAPTERS)
@pytest.mark.parametrize(
    "text",
    [
        "please log in",
        "login required",
        "unauthorized",
        "unauthenticated",
        "http 401",
        "http status 401",
        "status 401",
        "status: 401",
        "status_code 401",
        "code 401",
        "code: 401",
        "invalid api key",
        "invalid_api_key",
    ],
)
def test_unverified_auth_phrases_fall_back_to_worker_failed(backend, text):
    result = _parse_text_error(backend, text)

    assert result.error is not None
    assert result.error.code == "worker_failed"
    assert result.error.detail == text


@pytest.mark.parametrize(
    "backend,text",
    [
        ("claude", "401 unauthorized"),
        ("claude", "not authenticated"),
        ("claude", "authentication required"),
        ("codex", "api error: 401"),
        ("codex", "authentication_error"),
        ("codex", "please run /login"),
        ("codex", "not logged in"),
        ("codex", "not authenticated"),
        ("codex", "authentication required"),
        ("agy", "api error: 401"),
        ("agy", "401 unauthorized"),
        ("agy", "authentication_error"),
        ("agy", "please run /login"),
        ("agy", "not logged in"),
    ],
)
def test_other_harness_auth_phrases_fall_back_to_worker_failed(backend, text):
    result = _parse_text_error(backend, text)

    assert result.error is not None
    assert result.error.code == "worker_failed"
    assert result.error.detail == text
