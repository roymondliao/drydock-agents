import json
import re

from drydock_agents.core.adapter import Output, WorkerResult
from drydock_agents.core.errors import (
    Diagnostic,
    diagnostic,
    tool_denied_warning,
)
from drydock_agents.core.schemas import TaskResult


def _native_error(message: str, task: TaskResult) -> Diagnostic:
    normalized = message.lower()
    code = "worker_failed"
    layer = "harness"
    if "sandbox" in normalized and any(
        word in normalized
        for word in ("unavailable", "required", "failed", "operation not permitted")
    ):
        code, layer = "isolation_unavailable", "bash_sandbox"
    elif re.search(r"\bapi error:\s*401\b", normalized) or any(
        word in normalized
        for word in (
            "not logged in",
            "please run /login",
            "invalid api key",
            "authentication",
            "failed to authenticate",
            "unauthorized",
        )
    ):
        code, layer = "authentication_failed", "model_service"
    elif task.round is None and any(
        word in normalized
        for word in (
            "no conversation found",
            "no session found",
            "session not found",
            "could not find session",
            "unable to find session",
        )
    ):
        code = "resume_session_unavailable"
    elif any(
        word in normalized
        for word in (
            "model not found",
            "model does not exist",
            "access to it",
            "access to model",
            "model is not available",
            "model_not_found",
            "invalid model",
        )
    ):
        code, layer = "model_unavailable", "model_service"
    elif any(
        word in normalized
        for word in ("failed to connect", "unable to connect", "econn", "network error")
    ):
        code, layer = "model_connection_failed", "model_service"
    elif "effort" in normalized and any(
        word in normalized
        for word in ("invalid", "unsupported", "not supported", "unknown")
    ):
        code = "unsupported_effort"
    return diagnostic(
        code,
        detail=message,
        backend=task.backend,
        field={
            "unsupported_effort": "effort",
            "resume_session_unavailable": "session_id",
        }.get(code),
        value=task.effort if code == "unsupported_effort" else None,
        host=task.host,
        layer=layer,
        model=task.model,
    )


def _permission_warnings(denials: object, backend: str) -> tuple[Diagnostic, ...]:
    if not isinstance(denials, list):
        return ()
    warnings = []
    for denial in denials:
        if not isinstance(denial, dict):
            continue
        name = denial.get("tool_name")
        if not isinstance(name, str) or not name:
            continue
        parts = []
        tool_input = denial.get("tool_input")
        if name == "Bash" and isinstance(tool_input, dict):
            command = tool_input.get("command")
            if isinstance(command, str) and command.strip():
                parts.append(f"Requested command: {command}")
        reason = denial.get("reason")
        if isinstance(reason, str) and reason.strip():
            parts.append(f"Harness reason: {reason}")
        else:
            parts.append(
                "The harness did not report which permission rule denied this call."
            )
        call_id = denial.get("tool_use_id")
        if isinstance(call_id, str) and call_id:
            parts.append(f"Tool call ID: {call_id}")
        warnings.append(tool_denied_warning(backend, name, "\n".join(parts)))
    return tuple(warnings)


def parse_result(data: dict, output: Output, task: TaskResult) -> WorkerResult:
    response = data.get("result")
    session = data.get("session_id")
    if not isinstance(response, str):
        response = None
    if not isinstance(session, str) or not session.strip():
        session = None
    usage = {
        key: data[key]
        for key in ("usage", "modelUsage", "total_cost_usd")
        if key in data
    }
    model_usage = usage.get("modelUsage")
    model = (
        next(iter(model_usage))
        if isinstance(model_usage, dict) and len(model_usage) == 1
        else None
    )
    error = None
    if (
        output.returncode
        or data.get("is_error") is True
        or str(data.get("subtype", "")).startswith("error")
    ):
        errors = data.get("errors")
        parts = (
            [item for item in errors if isinstance(item, str)]
            if isinstance(errors, list)
            else []
        )
        message = (
            "\n".join(parts)
            or response
            or output.stderr.decode(errors="replace").strip()
        )
        error = _native_error(
            message or f"Claude exited with status {output.returncode}.", task
        )
    elif data.get("subtype") != "success" or response is None:
        error = diagnostic("worker_output_invalid")
    elif session is None:
        error = diagnostic("session_unavailable")
    return WorkerResult(
        warnings=_permission_warnings(data.get("permission_denials"), task.backend),
        response=response,
        session_id=session,
        model=model,
        usage=usage or None,
        error=error,
    )


def parse_json_result(output: Output, task: TaskResult) -> WorkerResult:
    try:
        data = json.loads(output.stdout)
        if not isinstance(data, dict) or data.get("type") != "result":
            raise ValueError
    except ValueError, UnicodeDecodeError:
        if output.returncode:
            detail = (output.stderr or output.stdout).decode(errors="replace").strip()
            error = _native_error(
                detail or f"Claude exited with status {output.returncode}.", task
            )
            if error.code != "worker_failed" or not output.stdout.strip():
                return WorkerResult(error=error)
        return WorkerResult(error=diagnostic("worker_output_invalid"))
    return parse_result(data, output, task)
