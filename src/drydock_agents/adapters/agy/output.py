import json

from drydock_agents.adapters.agy.diagnostics import failure_detail, native_error
from drydock_agents.adapters.agy.plugins.web import search_warning
from drydock_agents.adapters.agy.protocol import conversation_id, decode_event
from drydock_agents.core.adapter import Output, WorkerResult
from drydock_agents.core.errors import Diagnostic, diagnostic, tool_denied_warning
from drydock_agents.core.schemas import TaskResult


def _tool_warning(step: dict) -> Diagnostic | None:
    tool = step.get("tool_info")
    if step.get("state") not in ("DONE", "ERROR") or not isinstance(tool, dict):
        return None
    name = tool.get("name")
    if not isinstance(name, str):
        return None
    failure = tool.get("error")
    detail = "\n".join(
        text
        for text in (
            json.dumps(failure, ensure_ascii=False)
            if isinstance(failure, dict)
            else failure,
            tool.get("output"),
        )
        if isinstance(text, str) and text
    )
    if any(
        phrase in detail.lower().replace("_", " ")
        for phrase in (
            "permission denied",
            "operation not permitted",
            "denied by",
            "user-configured deny",
            "requires approval",
            "permission required",
        )
    ):
        return tool_denied_warning("agy", name, detail)
    return None


def parse_stream_result(output: Output, task: TaskResult) -> WorkerResult:
    result = None
    session_id = None
    invalid = False
    partial: list[str] = []
    warnings: list[Diagnostic] = []
    for line in output.stdout.splitlines():
        if not line.strip():
            continue
        event = decode_event(line)
        if event is None:
            invalid = True
            continue
        match event["event"]:
            case "init":
                session_id = conversation_id(event.get("conversation_id"))
            case "result":
                payload = event.get("result")
                if result is not None or not isinstance(payload, dict):
                    invalid = True
                else:
                    result = payload
            case "step_update":
                step = event.get("step_update")
                if not isinstance(step, dict):
                    continue
                if step.get("step_type") == "agent_response" and isinstance(
                    delta := step.get("text_delta"), str
                ):
                    partial.append(delta)
                if warning := _tool_warning(step):
                    warnings.append(warning)

    stderr = output.stderr.decode(errors="replace").strip()
    result = result or {}
    detail = failure_detail(result.get("error"), stderr)
    status = result.get("status")
    response = result.get("response")
    final_id = conversation_id(result.get("conversation_id"))
    conflicting_ids = bool(final_id and session_id and session_id != final_id)
    error = None
    if output.returncode or (status is not None and status != "SUCCESS"):
        error = native_error(
            detail or f"agy exited with status {output.returncode} ({status}).",
            task,
        )
    elif status != "SUCCESS" and detail:
        error = native_error(detail, task)
    elif invalid or status != "SUCCESS":
        error = diagnostic("worker_output_invalid", detail=detail or None)
    elif not final_id or conflicting_ids:
        error = diagnostic("session_unavailable")

    if session_id and (result or partial) and not task.web:
        warnings.append(search_warning())
    usage = result.get("usage")
    model = result.get("model")
    return WorkerResult(
        response=response
        if isinstance(response, str) and response
        else "".join(partial) or None,
        session_id=None if conflicting_ids else final_id or session_id,
        model=model if isinstance(model, str) else None,
        usage=usage if isinstance(usage, dict) else None,
        error=error,
        warnings=tuple(warnings),
        candidate_response=result.get("structured_output", response),
    )
