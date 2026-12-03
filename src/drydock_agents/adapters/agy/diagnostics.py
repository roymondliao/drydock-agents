from drydock_agents.core.errors import (
    Diagnostic,
    diagnostic,
    native_auth_failure,
    native_error_text,
)
from drydock_agents.core.schemas import TaskResult


def native_error(detail: str, task: TaskResult) -> Diagnostic:
    text = detail.lower()
    code, field = "worker_failed", None
    if text.startswith("failed to start: open ") and any(
        reason in text for reason in ("operation not permitted", "permission denied")
    ):
        code = "agy_profile_unavailable"
    elif "conversation" in text and any(
        reason in text
        for reason in (
            "not found",
            "failed to resume",
            "failed to load",
            "does not exist",
        )
    ):
        code, field = "resume_session_unavailable", "session_id"
    elif "invalid --effort" in text or (
        "effort" in text
        and any(word in text for word in ("does not support", "conflict"))
    ):
        code, field = "unsupported_effort", "effort"
    elif "invalid model selection" in text:
        code, field = "model_unavailable", "model"
    elif native_auth_failure(detail):
        code = "authentication_failed"
    elif "sandbox" in text and any(
        reason in text
        for reason in ("failed to initialize", "failed to start", "unavailable")
    ):
        code = "isolation_unavailable"
    elif text.startswith("failed to start:"):
        code = "worker_start_failed"
    return diagnostic(
        code,
        backend=task.backend,
        host=task.host,
        layer="harness",
        field=field,
        value=task.model
        if field == "model"
        else task.effort
        if field == "effort"
        else None,
        model=task.model,
        detail=detail,
    )


def failure_detail(native_error: object, stderr: str) -> str:
    native_error = native_error_text(native_error) or ""
    for line in reversed(native_error.splitlines() + stderr.splitlines()):
        if (position := line.lower().find("failed to start:")) != -1:
            return line[position:].strip()
    return "\n".join(dict.fromkeys(filter(None, (native_error, stderr))))
