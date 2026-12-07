import json
from uuid import UUID

from drydock_agents.adapters.codex.error_handler import native_error
from drydock_agents.core.adapter import Output, WorkerResult
from drydock_agents.core.error_rules import NativeError
from drydock_agents.core.errors import (
    Diagnostic,
    diagnostic,
    native_error_text,
    tool_denied_warning,
)
from drydock_agents.core.schemas import TaskResult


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
    final = None
    explicit_final = False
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
                if detail := native_error_text(event.get("error")) or native_error_text(
                    event
                ):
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
                    phase = item.get("phase")
                    if (
                        event["type"] == "item.completed"
                        and terminal is None
                        and (
                            phase == "final_answer"
                            or (phase is None and not explicit_final)
                        )
                    ):
                        final = item["text"]
                        explicit_final = phase == "final_answer"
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
        error = native_error(
            NativeError(details or f"Codex exited with status {output.returncode}."),
            task,
        )
    elif malformed or terminal != "completed":
        error = (
            native_error(NativeError(stderr), task)
            if stderr and terminal is None
            else diagnostic("worker_output_invalid")
        )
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
        response=final
        if final is not None and terminal == "completed" and error is None
        else ("\n\n".join(messages.values()) if messages else None),
        candidate_response=final,
        session_id=session,
        model=model,
        usage=usage,
        error=error,
        warnings=tuple(warnings),
    )
