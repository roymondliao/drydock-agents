import re
from dataclasses import dataclass

from drydock_agents.adapters.agy.error_handler import failure_detail, native_error
from drydock_agents.adapters.agy.plugins.web import search_warning
from drydock_agents.adapters.agy.protocol import conversation_id, decode_event
from drydock_agents.adapters.agy.usage import native_usage
from drydock_agents.core.adapter import Output, WorkerResult
from drydock_agents.core.error_rules import NativeError
from drydock_agents.core.errors import (
    Diagnostic,
    diagnostic,
    sandbox_failure_warning,
    tool_denied_warning,
)
from drydock_agents.core.schemas import TaskResult

# agy reports a denied permission check as a failed tool step whose error
# message starts with this sentence; the action may differ from the tool name.
_PERMISSION_CHECK = re.compile(r'permission check failed for (\w+) "([^"]*)"')
# agy prefixes a command's output with this note when the sandbox blocked it.
_SANDBOX_NOTE = "There were sandbox errors"
_SANDBOX_EVIDENCE = ("operation not permitted", "permission denied")
_SANDBOX_LINES = 5
_STEP_LIMIT = 20


@dataclass(frozen=True)
class _Denial:
    action: str
    target: str
    reason: str

    @property
    def detail(self) -> str:
        return f"{self.action} {self.target}: {self.reason}"


def _tool_info(step: dict) -> dict | None:
    tool = step.get("tool_info")
    return tool if isinstance(tool, dict) else None


def _denial(step: dict) -> _Denial | None:
    tool = _tool_info(step)
    if step.get("state") != "ERROR" or tool is None:
        return None
    error = tool.get("error")
    message = error.get("message") if isinstance(error, dict) else None
    if not isinstance(message, str) or not message.strip():
        return None
    reason = message.strip().splitlines()[0]
    if match := _PERMISSION_CHECK.match(reason):
        return _Denial(match[1], match[2], reason)
    return None


def _sandbox_warning(step: dict) -> Diagnostic | None:
    tool = _tool_info(step)
    if step.get("state") not in ("DONE", "ERROR") or tool is None:
        return None
    output = tool.get("output")
    name = tool.get("name")
    if not isinstance(output, str) or _SANDBOX_NOTE not in output:
        return None
    if not isinstance(name, str):
        name = "run_command"
    parameters = tool.get("parameters")
    command = parameters.get("CommandLine") if isinstance(parameters, dict) else None
    lines = [
        line.strip()
        for line in output.partition("Command output:")[2].splitlines()
        if line.strip()
    ]
    evidence = [
        line
        for line in lines
        if any(word in line.lower() for word in _SANDBOX_EVIDENCE)
    ] or lines[:1]
    heading = f"{name} {command}" if isinstance(command, str) else name
    detail = "\n".join((heading, *list(dict.fromkeys(evidence))[:_SANDBOX_LINES]))
    return sandbox_failure_warning("agy", name, detail)


def _steps_summary(steps: list[str]) -> str:
    shown = ", ".join(steps[-_STEP_LIMIT:])
    if len(steps) > _STEP_LIMIT:
        shown = f"... {shown}"
    return f"Steps before the round ended: {shown or 'none'}"


def parse_stream_result(output: Output, task: TaskResult) -> WorkerResult:
    result = None
    session_id = None
    invalid = False
    partial: list[str] = []
    warnings: list[Diagnostic] = []
    denials: list[_Denial] = []
    steps: list[str] = []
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
                tool = _tool_info(step)
                if tool is not None and step.get("state") in ("DONE", "ERROR"):
                    steps.append(f"{tool.get('name')} {step['state']}")
                if denial := _denial(step):
                    denials.append(denial)
                    warnings.append(
                        tool_denied_warning("agy", denial.action, denial.detail)
                    )
                elif warning := _sandbox_warning(step):
                    warnings.append(warning)

    stderr = output.stderr.decode(errors="replace").strip()
    result = result or {}
    detail = failure_detail(result.get("error"), stderr)
    status = result.get("status")
    response = result.get("response")
    final_id = conversation_id(result.get("conversation_id"))
    conflicting_ids = bool(final_id and session_id and session_id != final_id)
    ended_by_denial = () if response else _denied_actions(result)
    error = None
    if output.returncode or (status is not None and status != "SUCCESS"):
        error = native_error(
            NativeError(
                detail or f"agy exited with status {output.returncode} ({status})."
            ),
            task,
        )
    elif status != "SUCCESS" and detail:
        error = native_error(NativeError(detail), task)
    elif ended_by_denial:
        # A headless ask is auto-denied and agy ends the round without a reply.
        error = diagnostic(
            "worker_permission_denied",
            backend="agy",
            tool=", ".join(ended_by_denial),
            layer="harness",
            detail="\n".join(
                (
                    *(denial.detail for denial in denials),
                    *filter(None, (stderr,)),
                    _steps_summary(steps),
                )
            ),
        )
    elif invalid or status != "SUCCESS":
        error = diagnostic("worker_output_invalid", detail=detail or None)
    elif not final_id or conflicting_ids:
        error = diagnostic("session_unavailable")

    if session_id and (result or partial) and not task.web:
        warnings.append(search_warning())
    model = result.get("model")
    return WorkerResult(
        response=response
        if isinstance(response, str) and response
        else "".join(partial) or None,
        session_id=None if conflicting_ids else final_id or session_id,
        model=model if isinstance(model, str) else None,
        usage=native_usage(result.get("usage")),
        error=error,
        warnings=tuple(warnings),
        candidate_response=result.get("structured_output", response),
    )


def _denied_actions(result: dict) -> tuple[str, ...]:
    if result.get("structured_output") is not None:
        return ()
    denied = result.get("denied_actions")
    if not isinstance(denied, list):
        return ()
    actions = (
        item.get("action") if isinstance(item, dict) else None for item in denied
    )
    return tuple(dict.fromkeys(action for action in actions if isinstance(action, str)))
