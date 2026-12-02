import json
import shlex
from importlib.resources import files
from pathlib import Path

from drydock_agents.adapters.claude.output import parse_json_result
from drydock_agents.core.adapter import (
    Adapter,
    Command,
    Output,
    WorkerResult,
    unsupported_workspace_access,
)
from drydock_agents.core.errors import (
    WorkerError,
    native_error_text,
    redact_native_detail,
)
from drydock_agents.core.execution import run_process
from drydock_agents.core.profiles import profile_command, profile_diagnostic
from drydock_agents.core.schemas import TaskResult, WorkspaceAccess, response_schema

BASE_TOOLS = ("Read", "Grep", "Glob", "Edit", "Write", "Bash")
WEB_TOOLS = ("WebFetch", "WebSearch")
WEB_PERMISSION_RULES = (*WEB_TOOLS, "Bash(curl *)", "Bash(wget *)")
FILE_RULE_METACHARACTERS = frozenset(r"*?[]!\(),")
BASH_RULE_METACHARACTERS = FILE_RULE_METACHARACTERS | frozenset("${}|&;<>`'\"")


def _exact_rule_input(
    task: TaskResult, value: str, field: str, metacharacters: frozenset[str]
) -> str:
    if any(not char.isprintable() or char in metacharacters for char in value):
        raise unsupported_workspace_access(
            task,
            "Claude permission syntax cannot safely represent this value as a literal.",
            field=f"workspace_access.{field}",
        )
    return value


class ClaudeAdapter(Adapter):
    login_args = ("auth", "login")

    def command(
        self,
        task: TaskResult,
        cwd: Path,
        *,
        session_id: str | None = None,
        workspace_access: WorkspaceAccess | None = None,
    ) -> tuple[Command, dict]:
        tools = BASE_TOOLS + WEB_TOOLS if task.web else BASE_TOOLS
        dry_settings = files("drydock_agents.adapters.claude").joinpath(
            "dry-settings.json"
        )
        argv = (
            task.executable,
            "-p",
            "--output-format",
            "json",
            "--json-schema",
            response_schema(),
            "--safe-mode",
            "--strict-mcp-config",
            "--disable-slash-commands",
            "--no-chrome",
            "--tools",
            ",".join(tools),
            "--settings",
            dry_settings.read_text(encoding="utf-8"),
        )
        if session_id is not None:
            argv += ("--resume", session_id)
        if task.model is not None:
            argv += ("--model", task.model)
        # Claude's Edit rule covers Write and anchors at the worker's starting cwd.
        rules = ("Edit(/**)",)
        if workspace_access is not None:
            access = workspace_access
            worktree = _exact_rule_input(
                task, access.worktree, "worktree", FILE_RULE_METACHARACTERS
            )
            argv += ("--add-dir", worktree)
            if access.temp_dir is not None and access.temp_dir != worktree:
                argv += ("--add-dir", access.temp_dir)
            rules += (f"Edit(/{worktree.rstrip('/')}/**)",)
            if access.test_argv is not None:
                _exact_rule_input(task, worktree, "worktree", BASH_RULE_METACHARACTERS)
                test_command = shlex.join(
                    _exact_rule_input(
                        task, arg, f"test_argv[{index}]", BASH_RULE_METACHARACTERS
                    )
                    for index, arg in enumerate(access.test_argv)
                )
                rules += (f"Bash(cd {shlex.quote(worktree)})", f"Bash({test_command})")
        argv += ("--allowedTools", *rules)
        if task.web:
            argv += WEB_PERMISSION_RULES
        if task.effort != "backend_default":
            argv += ("--effort", task.effort)
        return profile_command(Command(argv, cwd, {"DRY_WORKER_DEPTH": "1"}), task), {
            "policy": "native",
            "context_filter": "partial",
            "requested_tools": list(tools),
            "web": task.web,
        }

    async def prepare_command(
        self,
        task: TaskResult,
        cwd: Path,
        *,
        session_id: str | None = None,
        workspace_access: WorkspaceAccess | None = None,
    ) -> tuple[Command, dict]:
        command = self.command(
            task, cwd, session_id=session_id, workspace_access=workspace_access
        )
        await self.check_setup(task, cwd)
        return command

    async def check_setup(self, task: TaskResult, cwd: Path) -> None:
        query = Command(
            (task.executable, "auth", "status", "--json"),
            cwd,
            {"DRY_WORKER_DEPTH": "1"},
        )
        detail = None
        status = None
        try:
            output = await run_process(profile_command(query, task))
            detail = output.stderr.decode(errors="replace").strip() or None
            status = json.loads(output.stdout)
        except OSError as exc:
            detail = str(exc)
        except ValueError:
            pass
        code = "worker_profile_authentication_unknown"
        if isinstance(status, dict):
            detail = native_error_text(status.get("error")) or detail
            if status.get("loggedIn") is False:
                code = "worker_profile_authentication_failed"
            elif output.returncode == 0 and status.get("loggedIn") is True:
                return
        raise WorkerError(
            profile_diagnostic(code, task).model_copy(
                update={"detail": redact_native_detail(detail) if detail else None}
            )
        )

    def parse(self, output: Output, task: TaskResult) -> WorkerResult:
        return parse_json_result(output, task)
