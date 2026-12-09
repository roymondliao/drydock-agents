import json
from uuid import UUID

from drydock_agents.adapters.codex.error_handler import native_error
from drydock_agents.adapters.codex.usage import native_usage
from drydock_agents.core.adapter import Output, WorkerResult
from drydock_agents.core.error_rules import NativeError
from drydock_agents.core.errors import (
    Diagnostic,
    diagnostic,
    native_error_text,
    sandbox_failure_warning,
    tool_denied_warning,
)
from drydock_agents.core.schemas import TaskResult

# Codex has no marker for a command its sandbox stopped. A failed command whose
# output has one of these phrases is reported as a possible sandbox failure.
_SANDBOX_EVIDENCE = ("operation not permitted", "permission denied", "sandbox denied")
_SANDBOX_LINES = 5
_SANDBOX_LINE_CHARS = 300
# Codex 0.174.0 emits a failed command with no exit code and no output when the
# worker asks to run it outside the sandbox: a headless run rejects the request.
_NOT_STARTED = (
    "Codex did not start this command and reported no exit code or output. "
    "Codex reports a command this way when the worker asks to run it outside "
    "the sandbox and the headless run cannot approve the request."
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


def _command_warning(item: dict) -> Diagnostic | None:
    command = item.get("command")
    heading = (
        command if isinstance(command, str) and command.strip() else "command_execution"
    )
    exit_code = item.get("exit_code")
    output = item.get("aggregated_output")
    if not isinstance(output, str):
        output = ""
    if item.get("status") == "failed" and exit_code is None and not output.strip():
        return tool_denied_warning(
            "codex", "command_execution", f"{heading}\n{_NOT_STARTED}"
        )
    if not isinstance(exit_code, int) or isinstance(exit_code, bool) or not exit_code:
        return None
    evidence = [
        line.strip()[:_SANDBOX_LINE_CHARS]
        for line in output.splitlines()
        if any(word in line.lower() for word in _SANDBOX_EVIDENCE)
    ]
    if not evidence:
        return None
    detail = "\n".join((heading, *list(dict.fromkeys(evidence))[:_SANDBOX_LINES]))
    return sandbox_failure_warning("codex", "command_execution", detail)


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
                usage = native_usage(event.get("usage"))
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
                elif (
                    event["type"] == "item.completed"
                    and item.get("type") == "command_execution"
                    and (warning := _command_warning(item)) is not None
                    and warning not in warnings
                ):
                    warnings.append(warning)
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
