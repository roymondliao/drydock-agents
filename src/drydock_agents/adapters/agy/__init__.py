import json
from collections.abc import Callable
from pathlib import Path
from uuid import UUID

from drydock_agents.core.adapter import (
    Adapter,
    Command,
    Output,
    WorkerResult,
    unsupported_workspace_access,
)
from drydock_agents.core.errors import (
    Diagnostic,
    WorkerError,
    diagnostic,
    native_auth_failure,
    native_error_text,
    tool_denied_warning,
)
from drydock_agents.core.execution import run_process
from drydock_agents.core.profiles import profile_command, profile_diagnostic
from drydock_agents.core.schemas import TaskResult, WorkspaceAccess, response_schema

WEB_RULES = ("read_url(*)", "execute_url(*)")
WORKER_ENV = {"DRY_WORKER_DEPTH": "1"}
SCOPED_VERSIONS = frozenset(("1.5.21", "1.5.22"))


def _encode_input(prompt: str) -> str:
    return json.dumps({"event": "user", "message": {"content": prompt}}) + "\n"


def _event(line: bytes) -> dict | None:
    try:
        event = json.loads(line)
    except ValueError, UnicodeError:
        return None
    return (
        event
        if isinstance(event, dict) and isinstance(event.get("event"), str)
        else None
    )


def _conversation_id(value: object) -> str | None:
    if isinstance(value, str):
        try:
            if str(UUID(value)) == value.lower():
                return value.lower()
        except ValueError:
            pass
    return None


def _confirm_conversation(session_id: str) -> Callable[[bytes], bool]:
    def accept(first_line: bytes) -> bool:
        # agy can fall back to a fresh session on an unknown --conversation.
        # Wait for native confirmation before sending a prompt with side effects.
        event = _event(first_line)
        return bool(
            event
            and event["event"] == "init"
            and _conversation_id(event.get("conversation_id")) == session_id
        )

    return accept


def _native_error(detail: str, task: TaskResult) -> Diagnostic:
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


def _failure_detail(native_error: object, stderr: str) -> str:
    native_error = native_error_text(native_error) or ""
    for line in reversed(native_error.splitlines() + stderr.splitlines()):
        if (position := line.lower().find("failed to start:")) != -1:
            return line[position:].strip()
    return "\n".join(dict.fromkeys(filter(None, (native_error, stderr))))


def _global_rules(
    stdout: bytes, *, include_allow: bool
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    reply = json.loads(stdout)
    if reply["status"] != "SUCCESS" or reply["command"]["name"] != "permissions":
        raise ValueError("No native permissions result")
    groups = reply["command"]["data"]["permissions"]
    if not isinstance(groups, list) or not all(
        isinstance(group, dict) for group in groups
    ):
        raise ValueError("Invalid native permissions groups")
    global_rules = [group for group in groups if group.get("scope") == "global"]
    if len(global_rules) != 1:
        raise ValueError("Expected one CLI global permission scope")
    scopes = ("deny", "allow") if include_allow else ("deny",)
    rules = {}
    for scope in scopes:
        entries = global_rules[0].get(scope, [])
        if not isinstance(entries, list) or not all(
            isinstance(rule, str) for rule in entries
        ):
            raise ValueError(f"Invalid CLI global {scope} rules")
        rules[scope] = tuple(entries)
    return rules["deny"], rules.get("allow", ())


async def _existing_permissions(
    task: TaskResult, cwd: Path, *, include_allow: bool = False
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    # Override only slash parsing for this read-only native query. Do not surface
    # the permission listing or parse unrelated settings or permission scopes.
    query = Command(
        (
            task.executable,
            "-p",
            "/permissions",
            "--output-format",
            "json",
            "--settings",
            '{"disableSlashCommands":false}',
        ),
        cwd,
        WORKER_ENV,
    )
    detail = None
    try:
        output = await run_process(profile_command(query, task))
        if output.returncode == 0:
            return _global_rules(output.stdout, include_allow=include_allow)
        stderr = output.stderr.decode(errors="replace").strip()
        try:
            native = json.loads(output.stdout)
        except ValueError:
            native = None
        if isinstance(native, dict):
            reported = native_error_text(native.get("error"))
        else:
            reported = next(
                (
                    line.strip()
                    for line in output.stdout.decode(errors="replace").splitlines()
                    if native_auth_failure(line)
                ),
                None,
            )
        detail = _failure_detail(reported, stderr)
        if native_auth_failure(reported or "") or native_auth_failure(stderr):
            raise WorkerError(
                profile_diagnostic(
                    "worker_profile_authentication_failed", task
                ).model_copy(update={"detail": detail})
            )
        if detail and detail.lower().startswith("failed to start:"):
            error = _native_error(detail, task)
            raise WorkerError(error)
    except KeyError, OSError, TypeError, ValueError:
        pass
    raise WorkerError(
        diagnostic("agy_permissions_unavailable", backend="agy", detail=detail or None)
    )


def _scope_rules(task: TaskResult, access: WorkspaceAccess | None) -> tuple[str, ...]:
    if access is None:
        return ()
    if task.version not in SCOPED_VERSIONS:
        raise unsupported_workspace_access(
            task,
            f"agy {task.version or 'version unknown'} has no verified per-round settings support. "
            f"Verified versions: {', '.join(sorted(SCOPED_VERSIONS))}.",
            field="workspace_access.runtime_dirs"
            if access.runtime_dirs
            else "workspace_access",
        )
    requests = [
        ("write_file", access.worktree, "worktree"),
        ("write_file", access.temp_dir, "temp_dir"),
        *(
            ("read_file", path, f"runtime_dirs[{index}]")
            for index, path in enumerate(access.runtime_dirs)
        ),
    ]
    rules = []
    for operation, directory, field in requests:
        if directory is None:
            continue
        if any(not char.isprintable() or char in r"*?[]\()," for char in directory):
            raise unsupported_workspace_access(
                task,
                "agy requires a literal absolute directory for a sandbox mount.",
                field=f"workspace_access.{field}",
            )
        rules.append(f"{operation}({directory})")
    return tuple(rules)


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


class AgyAdapter(Adapter):
    login_args = ("acp", "--login")

    async def check_setup(self, task: TaskResult, cwd: Path) -> None:
        await _existing_permissions(task, cwd)

    def command(
        self,
        task: TaskResult,
        cwd: Path,
        *,
        session_id: str | None = None,
        existing_deny: tuple[str, ...] = (),
        existing_allow: tuple[str, ...] = (),
        workspace_access: WorkspaceAccess | None = None,
    ) -> tuple[Command, dict]:
        # Adding read_url(*) to allow can override effective sandbox URL
        # restrictions. Web mode relies on the grants already effective in agy.
        dry_deny = ("mcp(*)",) if task.web else ("mcp(*)", *WEB_RULES)
        permissions = {"deny": tuple(dict.fromkeys((*existing_deny, *dry_deny)))}
        argv = (
            task.executable,
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--disable-slash-commands",
            "--json-schema",
            response_schema(),
        )
        if task.model is not None:
            argv += (f"--model={task.model}",)
        if task.effort != "backend_default":
            argv += (f"--effort={task.effort}",)
        if session_id is not None:
            argv += ("--conversation", session_id)
        if rules := _scope_rules(task, workspace_access):
            # --add-dir is retained in the original conversation's workspace.
            # Derive the mount permissions from this invocation's settings.
            argv += ("--sandbox",)
            permissions["allow"] = tuple(dict.fromkeys((*existing_allow, *rules)))
        command = Command(
            argv,
            cwd,
            WORKER_ENV,
            encode_input=_encode_input,
            accept_input=_confirm_conversation(session_id) if session_id else None,
            session_file=("--settings", json.dumps({"permissions": permissions})),
        )
        return profile_command(command, task), {
            "policy": "native",
            "context_filter": "partial",
            "context_limitations": [
                "rules",
                "hooks",
                "skill_catalog",
                "plugins",
                "mcp_discovery",
            ],
            "web": task.web,
            "web_url_access": "native" if task.web else "deny",
            "web_search": "native",
        }

    def parse(self, output: Output, task: TaskResult) -> WorkerResult:
        result = None
        session_id = None
        invalid = False
        partial: list[str] = []
        warnings: list[Diagnostic] = []
        for line in output.stdout.splitlines():
            if not line.strip():
                continue
            event = _event(line)
            if event is None:
                invalid = True
                continue
            match event["event"]:
                case "init":
                    session_id = _conversation_id(event.get("conversation_id"))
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
        detail = _failure_detail(result.get("error"), stderr)
        status = result.get("status")
        response = result.get("response")
        final_id = _conversation_id(result.get("conversation_id"))
        conflicting_ids = bool(final_id and session_id and session_id != final_id)
        error = None
        if output.returncode or (status is not None and status != "SUCCESS"):
            error = _native_error(
                detail or f"agy exited with status {output.returncode} ({status}).",
                task,
            )
        elif status != "SUCCESS" and detail:
            error = _native_error(detail, task)
        elif invalid or status != "SUCCESS":
            error = diagnostic("worker_output_invalid", detail=detail or None)
        elif not final_id or conflicting_ids:
            error = diagnostic("session_unavailable")

        if session_id and (result or partial) and not task.web:
            warnings.append(
                diagnostic(
                    "agy_web_search_available", backend="agy", severity="warning"
                )
            )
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

    async def prepare_command(
        self,
        task: TaskResult,
        cwd: Path,
        *,
        session_id: str | None = None,
        workspace_access: WorkspaceAccess | None = None,
    ) -> tuple[Command, dict]:
        rules = _scope_rules(task, workspace_access)
        existing_deny, existing_allow = await _existing_permissions(
            task, cwd, include_allow=bool(rules)
        )
        return self.command(
            task,
            cwd,
            session_id=session_id,
            existing_deny=existing_deny,
            existing_allow=existing_allow,
            workspace_access=workspace_access,
        )
