import json
from uuid import UUID

from drydock_agents.core.adapter import Output, WorkerResult
from drydock_agents.core.errors import Diagnostic, diagnostic, tool_denied_warning
from drydock_agents.core.schemas import TaskResult


def _native_error(detail: str, task: TaskResult) -> Diagnostic:
    text = detail.lower()
    code, field = "worker_failed", None
    if any(
        phrase in text
        for phrase in ("no rollout found", "thread not found", "session not found")
    ):
        code, field = "resume_session_unavailable", "session_id"
    elif any(
        phrase in text
        for phrase in (
            "unauthorized",
            "not logged in",
            "http 401",
            "status 401",
            "401 unauthorized",
            "invalid api key",
            "codex login",
            "login required",
        )
    ):
        code = "authentication_failed"
    elif "sandbox" in text and any(
        phrase in text for phrase in ("failed", "not permitted", "unavailable")
    ):
        code = "isolation_unavailable"
    elif any(
        term in text
        for term in (
            "reasoning_effort",
            "reasoning effort",
            "reasoning.effort",
            "reasoningeffortparam",
        )
    ) and any(
        phrase in text
        for phrase in ("invalid", "unsupported", "not supported", "unknown")
    ):
        code, field = "unsupported_effort", "effort"
    elif "model" in text and any(
        phrase in text
        for phrase in (
            "unsupported",
            "not supported",
            "not found",
            "model_not_found",
            "invalid model",
        )
    ):
        code, field = "model_unavailable", "model"
    elif "config" in text and any(
        phrase in text for phrase in ("invalid", "error", "failed")
    ):
        return diagnostic(
            "configuration_invalid",
            reason=detail.rstrip("."),
            setting="the native settings and the requested model/effort",
            path="Codex config.toml",
            detail=detail,
            backend=task.backend,
            host=task.host,
            layer="harness",
        )
    elif any(
        phrase in text
        for phrase in (
            "error sending request",
            "failed to connect",
            "connection refused",
            "dns error",
            "network error",
        )
    ):
        code = "model_connection_failed"
    return diagnostic(
        code,
        detail=detail,
        backend=task.backend,
        field=field,
        value=task.effort
        if field == "effort"
        else task.model
        if field == "model"
        else None,
        model=task.model,
        host=task.host,
        layer="harness",
    )


def _thread_id(value: object) -> str | None:
    if isinstance(value, str):
        try:
            if str(UUID(value)) == value.lower():
                return value.lower()
        except ValueError:
            pass
    return None


def _message(payload: object) -> str | None:
    if isinstance(payload, dict):
        payload = payload.get("message")
    return payload if isinstance(payload, str) and payload.strip() else None


def parse_jsonl_result(output: Output, task: TaskResult) -> WorkerResult:
    session = model = None
    usage = None
    messages: dict[str, str] = {}
    warnings: list[Diagnostic] = []
    errors: list[str] = []
    terminal = None
    malformed = False

    for line in output.stdout.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError, UnicodeDecodeError:
            malformed = True
            continue
        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
            malformed = True
            continue
        match event["type"]:
            case "thread.started":
                session = _thread_id(event.get("thread_id"))
            case "turn.completed":
                terminal = "completed"
                if isinstance(event.get("usage"), dict):
                    usage = event["usage"]
            case "turn.failed" | "error":
                if event["type"] == "turn.failed":
                    terminal = "failed"
                if detail := _message(event.get("error")) or _message(event):
                    errors.append(detail)
                else:
                    errors.append("Codex reported a failed turn.")
            case "warning":
                if detail := _message(event):
                    warnings.append(
                        diagnostic(
                            "worker_warning",
                            backend=task.backend,
                            severity="warning",
                            detail=detail,
                        )
                    )
            case "item.completed" | "item.updated":
                item = event.get("item")
                if not isinstance(item, dict):
                    continue
                if item.get("type") == "agent_message" and isinstance(
                    item.get("text"), str
                ):
                    messages[str(item.get("id", len(messages)))] = item["text"]
                elif item.get("type") == "error" and (detail := _message(item)):
                    warnings.append(
                        diagnostic(
                            "worker_warning",
                            backend=task.backend,
                            severity="warning",
                            detail=detail,
                        )
                    )
                elif item.get("type") == "command_execution" and item.get("exit_code"):
                    detail = str(item.get("aggregated_output", ""))
                    if any(
                        phrase in detail.lower()
                        for phrase in (
                            "operation not permitted",
                            "permission denied",
                            "sandbox denied",
                        )
                    ):
                        warnings.append(
                            tool_denied_warning("codex", "command_execution", detail)
                        )
        if isinstance(event.get("model"), str):
            model = event["model"]

    error = None
    stderr = output.stderr.decode(errors="replace").strip()
    if (
        output.returncode
        or terminal == "failed"
        or (errors and terminal != "completed")
    ):
        details = "\n".join(dict.fromkeys([*errors, *([stderr] if stderr else [])]))
        error = _native_error(
            details or f"Codex exited with status {output.returncode}.", task
        )
    elif malformed or terminal != "completed" or not messages:
        error = diagnostic("worker_output_invalid")
    elif session is None:
        error = diagnostic("session_unavailable")
    if not output.returncode and terminal == "completed":
        for detail in dict.fromkeys(errors):
            code = (
                "worker_reconnected"
                if error is None and detail.lower().startswith("reconnecting")
                else "worker_warning"
            )
            warnings.append(
                diagnostic(
                    code, backend=task.backend, severity="warning", detail=detail
                )
            )
    return WorkerResult(
        response="\n\n".join(messages.values()) if messages else None,
        session_id=session,
        model=model,
        usage=usage,
        error=error,
        warnings=tuple(warnings),
    )
