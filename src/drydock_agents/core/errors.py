"""Messages the main agent can act on, shared by the CLI and MCP."""

import re
from typing import Literal

from pydantic import BaseModel, ValidationError


def mcp_tasks_required_message(operation: Literal["start", "resume"]) -> str:
    fallback = (
        "，沿用原 backend、session ID 與 workspace" if operation == "resume" else ""
    )
    return (
        "此次 MCP 請求未宣告 io.modelcontextprotocol/tasks 背景任務能力，worker 尚未啟動。"
        "若本次目的是驗證 MCP 派工，請回報此結果。"
        f"若任務允許改用 CLI，請透過 host 在背景執行 dry-worker {operation}"
        f"{fallback}，並收取 stdout 與退出碼。"
    )


class Diagnostic(BaseModel):
    code: str
    severity: Literal["error", "warning"] = "error"
    message: str
    remedy: str
    detail: str | None = None
    backend: str | None = None
    field: str | None = None
    value: str | int | bool | None = None
    model: str | None = None
    supported: list[str] | None = None
    host: str | None = None
    layer: str | None = None
    category: Literal["incomplete", "execution_failed"] | None = None


# Keys are stable machine-readable codes. Messages describe the observed
# condition; remedies tell the caller what it can safely do next.
_MESSAGES = {
    "backend_selection_invalid": (
        "Invalid backend selection in {setting}. {reason}.",
        "Correct the selection in DRY_WORKER_BACKENDS or ~/.drydock-agents/config.toml. See docs/Worker-Profiles.md.",
    ),
    "init_requires_terminal": (
        "dry-worker init needs an interactive terminal.",
        "Run dry-worker init in your terminal or configure DRY_WORKER_BACKENDS in the MCP host.",
    ),
    "init_login_failed": (
        "The native {backend} setup did not complete. The saved backend selection was kept.",
        "See {guide} for {value}, then rerun dry-worker init.",
    ),
    "invalid_input": (
        "The dispatch request was rejected before launch: {reason}.",
        "Correct {field} and submit the request again.",
    ),
    "invalid_cli_usage": (
        "The command could not run. {reason}",
        "Check the arguments with {command} --help and run the corrected command.",
    ),
    "configuration_invalid": (
        "The runner could not use its configuration: {reason}. No worker was started.",
        "Check {setting} in the runner environment or {path}, then retry.",
    ),
    "codex_dry_config_unavailable": (
        "Codex configuration could not be checked for dry-mode MCP settings. No worker was started.",
        "Check the effective configuration with codex mcp list in the runner environment.",
    ),
    "agy_profile_unavailable": (
        "agy could not start with the native profile in this runner environment.",
        "Use a runner that has permission to access the native agy profile.",
    ),
    "agy_permissions_unavailable": (
        "agy did not provide its native permissions. No worker was started.",
        "Check that agy can report its CLI permissions in this runner environment.",
    ),
    "recursive_dispatch": (
        "A worker attempted to launch another runner. No nested worker was started.",
        "Return the remaining work to the main agent so it can dispatch it directly.",
    ),
    "runner_closing": (
        "This runner is shutting down and did not start this worker.",
        "Submit the request through a new runner.",
    ),
    "worker_limit": (
        "All worker slots on this runner are in use. This request did not start.",
        "Wait for an active worker to finish, then submit this request again.",
    ),
    "worker_profile_missing": (
        "The dedicated {backend} profile does not exist at {value}. No worker was started.",
        "Have the user set up the dedicated profile at {value} using {guide}.",
    ),
    "worker_profile_unavailable": (
        "The runner cannot use the dedicated {backend} profile at {value}. No worker was started.",
        "Check ownership, directory permissions and host access for {value}. See {guide}.",
    ),
    "worker_profile_authentication_failed": (
        "Native {backend} authentication is unavailable for the dedicated profile at {value}.",
        "Have the user run dry-worker init or check native authentication at {value} using {guide}.",
    ),
    "workspace_unavailable": (
        "The runner could not prepare a private work directory. No worker was started.",
        "Choose a writable, owner-only workspace_root and retry.",
    ),
    "workspace_access_unsupported": (
        "The {backend} adapter cannot apply the requested workspace access. No worker was started.",
        "Use a backend that supports the requested access.",
    ),
    "browser_runtime_unavailable": (
        "The runner could not prepare the host browser test. No worker was started.",
        "Check the worktree and test executable in the runner's environment.",
    ),
    "browser_policy_unavailable": (
        "The native {backend} policy cannot isolate this browser round. No worker was started.",
        "Check the native policy details and use a supported browser configuration.",
    ),
    "browser_test_not_run": (
        "The worker did not run the required browser test.",
        "Ask the worker to invoke the browser test launcher during the round.",
    ),
    "browser_test_failed": (
        "The last browser test exited with code {exit_code}.",
        "Inspect the browser test log and fix the failing test or application.",
    ),
    "browser_test_error": (
        "The last browser test did not finish normally ({status}).",
        "Inspect the browser test log for execution details.",
    ),
    "browser_cleanup_failed": (
        "The runner could not finish cleaning up the browser round.",
        "Check the host test process group and browser test logs.",
    ),
    "resume_workspace_unavailable": (
        "The runner could not reuse the original private workspace. No worker was started.",
        "Check the original workspace path, the configured workspace root, and ownership and permissions.",
    ),
    "resume_session_unavailable": (
        "The harness could not confirm continuation of the requested session.",
        "Check the original session ID in the native {backend} profile. See docs/Worker-Profiles.md.",
    ),
    "execution_timeout": (
        "The run reached its {timeout_s}-second time limit.",
        "Check any returned response and workspace for partial work before retrying with a longer timeout.",
    ),
    "worker_start_failed": (
        "The runner could not start or communicate with the harness process.",
        "Check the harness executable in the runner environment and inspect any workspace before retrying.",
    ),
    "runner_failed": (
        "The runner encountered an unexpected problem while handling this task.",
        "Check the workspace for partial work before deciding whether to dispatch again.",
    ),
    "authentication_failed": (
        "{backend} could not authenticate with the model service.",
        "Have the user sign in through the harness in the runner environment, then retry.",
    ),
    "model_unavailable": (
        "{backend} could not use {model_description}.",
        "Choose a model available to this harness account and retry.",
    ),
    "unsupported_effort": (
        "{backend} rejected the requested reasoning effort for {model_description}.",
        "Select an effort supported by this model and retry.",
    ),
    "isolation_unavailable": (
        "The harness reported that its required sandbox is unavailable.",
        "Use a host that supports the configured sandbox, then retry.",
    ),
    "model_connection_failed": (
        "The harness could not connect to the model service.",
        "Check connectivity from the runner environment before dispatching again.",
    ),
    "worker_warning": (
        "{backend} reported a native warning.",
        "See warnings[].detail in this round's JSON result for the original warning.",
    ),
    "worker_reconnected": (
        "{backend} reconnected and this round completed successfully.",
        "Use the returned response. This round does not need to be dispatched again.",
    ),
    "agy_web_search_available": (
        "agy can still use its native search_web tool with web=false.",
        "Use a backend that can disable web search if the task requires it.",
    ),
    "worker_failed": (
        "The harness reported a failure or exited abnormally.",
        "Check the response, exit information and workspace before deciding which work to retry.",
    ),
    "worker_output_invalid": (
        "The harness did not return a usable final result.",
        "Check the workspace for partial work and verify that the installed harness supports this output format.",
    ),
    "worker_permission_denied": (
        "{backend} denied {tool} because the action needed approval that a headless run cannot give, so the round ended without a final answer.",
        "Review the response and the worktree for work done before the denial. To continue, resume this session with the target covered by workspace_access, or with a task that avoids it.",
    ),
    "response_schema_invalid": (
        "The worker answer did not match the response schema at {field}.",
        "Expected a JSON object with an answer string and an artifacts array of strings. Review the original response before asking the worker to correct it.",
    ),
    "session_unavailable": (
        "The harness returned a response without a usable session ID.",
        "Use the returned response. If follow-up is needed, send its relevant context in a new task.",
    ),
}


def diagnostic(code: str, **context) -> Diagnostic:
    message, remedy = _MESSAGES[code]
    model = context.get("model")
    model_description = f"model {model}" if model else "the harness default model"
    # Operation-specific guidance shares the existing public codes.
    public_code = {
        "model_connection_failed": "worker_start_failed",
        "worker_reconnected": "worker_warning",
        "worker_profile_authentication_failed": "authentication_failed",
        "agy_web_search_available": "worker_warning",
        "agy_profile_unavailable": "worker_start_failed",
        "agy_permissions_unavailable": "configuration_invalid",
        "codex_dry_config_unavailable": "configuration_invalid",
        "resume_workspace_unavailable": "workspace_unavailable",
        "resume_session_unavailable": "session_unavailable",
    }.get(code, code)
    return Diagnostic(
        code=public_code,
        message=message.format(model_description=model_description, **context),
        remedy=remedy.format(**context),
        **context,
    )


class WorkerError(Exception):
    def __init__(self, error: Diagnostic):
        super().__init__(error.message)
        self.error = error


def backend_guidance(backend: str, reason: str) -> tuple[str, str]:
    reasons = {
        "backend_disabled": f"The {backend} backend is disabled for this process.",
        "unknown_backend": f"The runner does not recognize {backend!r}.",
        "adapter_missing": f"This release does not support dispatching workers to {backend}.",
        "cli_missing": f"The runner cannot find the {backend} CLI on its PATH.",
    }
    if reason == "backend_disabled":
        return reasons[
            reason
        ], "Run dry-worker init or adjust DRY_WORKER_BACKENDS for this process."
    remedy = (
        f"Check that {backend} is installed and visible on the runner's PATH."
        if reason == "cli_missing"
        else "Choose an available backend from dry-worker backends."
    )
    return reasons[reason], remedy


def backend_unavailable(backend: str, reason: str, available: list[str]) -> Diagnostic:
    message, remedy = backend_guidance(backend, reason)
    message += " No worker was started."
    if reason == "backend_disabled":
        return Diagnostic(
            code="backend_disabled",
            backend=backend,
            field="backend",
            value=backend,
            supported=available,
            message=message,
            remedy=remedy,
        )
    if available:
        message += f" Available backends: {', '.join(available)}."
        alternative = f"Submit with backend={available[0]} if it suits the task."
        remedy = f"{remedy} {alternative}" if reason == "cli_missing" else alternative
    elif reason != "cli_missing":
        remedy = "Install a supported harness visible to the runner, then check dry-worker backends."
    return Diagnostic(
        code="backend_unavailable",
        message=message,
        remedy=remedy,
        backend=backend,
        field="backend",
        value=backend,
        supported=available,
    )


def validation_error(exc: ValidationError) -> WorkerError:
    issue = exc.errors(include_url=False, include_context=False)[0]
    field = field_path(issue["loc"], root="request")
    value = issue.get("input")
    if (
        issue["type"] == "extra_forbidden"
        or issue["loc"][:1] == ("workspace_access",)
        or field.partition("[")[0] in ("task", "context", "requirements", "request")
        or not isinstance(value, (str, int, bool))
    ):
        value = None
    return WorkerError(
        diagnostic(
            "invalid_input",
            reason=issue["msg"].removeprefix("Value error, ").rstrip("."),
            field=field,
            value=value,
        )
    )


def field_path(location: tuple[str | int, ...], *, root: str) -> str:
    return (
        "".join(
            f"[{part}]" if isinstance(part, int) else (f".{part}" if index else part)
            for index, part in enumerate(location)
        )
        or root
    )


_NATIVE_AUTH_VALUE = r"""(?:bearer|basic) +[^\s,;"']+"""
_NATIVE_CREDENTIAL_FIELD = r"""["']?(?:[\w-]*api[_-]?key|access[_-]?token|refresh[_-]?token|password|authorization)["']?\s*[:=]\s*"""
_AUTHORIZATION_HEADER = re.compile(
    r"^([ \t]*Authorization[ \t]*:[ \t]*)[^ \t\r\n](?:[^\r\n]*[^ \t\r\n])?",
    re.IGNORECASE | re.MULTILINE,
)


def redact_authorization_headers(text: str) -> str:
    return _AUTHORIZATION_HEADER.sub(r"\1[redacted]", text)


def native_credential_line(text: str) -> bool:
    return bool(
        re.match(
            rf"[ \t]*(?:[{{,][ \t]*)?(?:{_NATIVE_CREDENTIAL_FIELD}|{_NATIVE_AUTH_VALUE})",
            text,
            re.IGNORECASE,
        )
    )


def redact_native_detail(text: str) -> str:
    text = redact_authorization_headers(text)
    text = re.sub(rf"(?i)\b{_NATIVE_AUTH_VALUE}", "[redacted authorization]", text)
    text = re.sub(
        rf"""(?i)({_NATIVE_CREDENTIAL_FIELD})(?:"[^"]*"|'[^']*'|[^\s,;}}]+)""",
        r"\1[redacted]",
        text,
    )
    return re.sub(r"\b(?:sk-[\w-]{8,}|AIza[\w-]{20,})\b", "[redacted]", text)


def native_error_text(value: object) -> str | None:
    if isinstance(value, str):
        return value if value.strip() else None
    if not isinstance(value, dict):
        return None
    evidence = []
    for key in ("status", "status_code", "code", "type"):
        item = value.get(key)
        if isinstance(item, (str, int)) and not isinstance(item, bool):
            if key != "type" or item != "error":
                evidence.append(f"{key}: {item}")
    if message := value.get("message"):
        if isinstance(message, str):
            evidence.append(message)
    return "\n".join(evidence) or None


def native_auth_failure(detail: str) -> bool:
    return bool(
        re.search(
            r"(?im)\b(?:(?:api error|http(?: status)?|status(?:_code)?|code)\s*:?\s*401|401 unauthorized)\b"
            r"|\b(?:authentication_error|invalid_api_key|invalid api key|please run /login|"
            r"please log in|not logged in|not authenticated|authentication required|login required)\b"
            r"|^(?:unauthorized|unauthenticated)\.?$",
            detail,
        )
    )


def tool_denied_warning(backend: str, tool: str, detail: str) -> Diagnostic:
    return Diagnostic(
        severity="warning",
        code="tool_permission_denied",
        backend=backend,
        message=f"{backend} reported a permission denial for {tool} during this run.",
        detail=detail,
        remedy="Review the response for missing work. If the denied operation is needed, ask the user to authorize it through the harness.",
    )


def sandbox_failure_warning(backend: str, tool: str, detail: str) -> Diagnostic:
    return Diagnostic(
        severity="warning",
        code="sandbox_error",
        backend=backend,
        message=f"{backend} reported that its sandbox may have caused {tool} to fail.",
        detail=detail,
        remedy="Check whether the failure comes from the sandbox rather than the task. Run the command outside the worker to confirm.",
    )
