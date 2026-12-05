import json
import re

from drydock_agents.core.adapter import Output, WorkerResult
from drydock_agents.core.errors import (
    Diagnostic,
    diagnostic,
    native_credential_line,
    native_error_text,
    native_auth_failure,
    redact_native_detail,
    tool_denied_warning,
)
from drydock_agents.core.schemas import TaskResult, native_session_id

_API_ERROR = r"\bAPI Error:"


def _native_error(message: str, task: TaskResult, *, resume: bool) -> Diagnostic:
    normalized = message.lower()
    code = "worker_failed"
    layer = "harness"
    if "sandbox" in normalized and any(
        word in normalized
        for word in ("unavailable", "required", "failed", "operation not permitted")
    ):
        code, layer = "isolation_unavailable", "bash_sandbox"
    elif native_auth_failure(message):
        code, layer = "authentication_failed", "model_service"
    elif resume and any(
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
        if isinstance(tool_input, dict):
            if name == "Bash":
                command = tool_input.get("command")
                if isinstance(command, str) and command.strip():
                    parts.append(f"Requested command: {command}")
            elif name in ("Write", "Edit"):
                path = tool_input.get("file_path")
                if isinstance(path, str) and path.strip():
                    parts.append(f"Requested path: {path}")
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


def _redact_failed_result(response: str, diagnostics: list[str]) -> str:
    # An echoed diagnostic can carry credentials on adjacent continuation lines.
    # Regular output ends the block, even when it contains a credential example.
    fragments = {
        line.strip()
        for diagnostic_text in diagnostics
        for line in diagnostic_text.splitlines()
        if line.strip()
    }
    pattern = re.compile(
        "|".join([_API_ERROR, *(re.escape(line) for line in fragments)]),
        re.IGNORECASE,
    )
    projected = []
    block: list[str] = []
    matched = False
    for line in response.splitlines(keepends=True):
        if pattern.search(line):
            matched = True
            block.append(line)
            continue
        if block and native_credential_line(line):
            block.append(line)
            continue
        if block:
            projected.append(redact_native_detail("".join(block)))
            block.clear()
        projected.append(line)
    if block:
        projected.append(redact_native_detail("".join(block)))
    if not diagnostics and not matched:
        return redact_native_detail(response)
    return "".join(projected)


def parse_result(
    data: dict, output: Output, task: TaskResult, *, resume: bool = False
) -> WorkerResult:
    response = data.get("result")
    session = native_session_id(data.get("session_id"))
    if not isinstance(response, str):
        response = None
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
            [detail for item in errors if (detail := native_error_text(item))]
            if isinstance(errors, list)
            else []
        )
        if (explicit := native_error_text(data.get("error"))) and explicit not in parts:
            parts.append(explicit)
        stderr = output.stderr.decode(errors="replace").strip()
        response_error = None
        if response and (evidence := re.search(_API_ERROR, response, re.IGNORECASE)):
            response_error = response[evidence.start() :].splitlines()[0]
        message = "\n".join(parts) or response_error or stderr or response
        error = _native_error(
            message or f"Claude exited with status {output.returncode}.",
            task,
            resume=resume,
        )
        if response:
            response = _redact_failed_result(
                response, [*parts, *([stderr] if stderr else [])]
            )
    elif data.get("subtype") != "success":
        error = diagnostic("worker_output_invalid")
    elif session is None:
        error = diagnostic("session_unavailable", field="session_id", layer="harness")
    return WorkerResult(
        warnings=_permission_warnings(data.get("permission_denials"), task.backend),
        response=response,
        session_id=session,
        model=model,
        usage=usage or None,
        error=error,
        candidate_response=data.get("structured_output"),
    )


def parse_json_result(
    output: Output, task: TaskResult, *, resume: bool = False
) -> WorkerResult:
    try:
        data = json.loads(output.stdout)
        if not isinstance(data, dict) or data.get("type") != "result":
            raise ValueError
    except ValueError, UnicodeDecodeError:
        detail = output.stderr.decode(errors="replace").strip()
        response = output.stdout.decode(errors="replace") or None
        if output.returncode:
            if response and (
                re.match(
                    rf"(?:Failed to authenticate\.\s+)?{_API_ERROR}",
                    response.lstrip(),
                    re.IGNORECASE,
                )
                or (detail and response.strip() == detail)
            ):
                detail = detail or response.strip()
                response = redact_native_detail(response)
            error = _native_error(
                detail or f"Claude exited with status {output.returncode}.",
                task,
                resume=resume,
            )
            if error.code != "worker_failed" or not output.stdout.strip():
                return WorkerResult(response=response, error=error)
        return WorkerResult(
            response=response,
            error=diagnostic(
                "worker_output_invalid",
                detail=detail
                or (
                    f"Claude exited with status {output.returncode}."
                    if output.returncode
                    else None
                ),
            ),
        )
    return parse_result(data, output, task, resume=resume)
