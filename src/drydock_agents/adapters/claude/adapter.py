import json
from importlib.resources import files
from pathlib import Path

from drydock_agents.adapters.claude.output import parse_json_result
from drydock_agents.adapters.claude.plugins.browser import (
    browser_settings,
    verify_browser_account,
)
from drydock_agents.adapters.claude.plugins.web import web_rules
from drydock_agents.adapters.claude.workspace_access import workspace_rules
from drydock_agents.core.adapter import (
    Adapter,
    Command,
    Output,
    WorkerResult,
)
from drydock_agents.core.browser.policy import browser_workspace
from drydock_agents.core.browser.round import BrowserBinding
from drydock_agents.core.errors import (
    WorkerError,
    native_error_text,
    redact_native_detail,
)
from drydock_agents.core.execution import run_process
from drydock_agents.core.profiles import profile_command, profile_diagnostic
from drydock_agents.core.schemas import TaskResult, WorkspaceAccess, response_schema

BASE_TOOLS = ("Read", "Grep", "Glob", "Edit", "Write", "Bash")


class ClaudeAdapter(Adapter):
    login_args = ("auth", "login")

    def command(
        self,
        task: TaskResult,
        cwd: Path,
        *,
        session_id: str | None = None,
        workspace_access: WorkspaceAccess | None = None,
        browser: BrowserBinding | None = None,
    ) -> tuple[Command, dict]:
        extra_tools, web_permissions = web_rules(task.web)
        tools = BASE_TOOLS + extra_tools
        settings = (
            files("drydock_agents.adapters.claude")
            .joinpath("dry-settings.json")
            .read_text(encoding="utf-8")
        )
        browser_args: tuple[str, ...] = ()
        browser_permissions: tuple[str, ...] = ()
        if browser is not None:
            workspace_access = browser_workspace(task, cwd, workspace_access, browser)
            browser_args, settings, rule = browser_settings(
                task, cwd, browser, workspace_access, json.loads(settings)
            )
            browser_permissions = (rule,)
            workspace_access = workspace_access.model_copy(update={"test_argv": None})
        argv = (
            task.executable,
            "-p",
            "--output-format",
            "json",
            "--json-schema",
            response_schema(),
            "--safe-mode",
            *browser_args,
            "--strict-mcp-config",
            "--disable-slash-commands",
            "--no-chrome",
            "--tools",
            ",".join(tools),
            "--settings",
            settings,
        )
        if session_id is not None:
            argv += ("--resume", session_id)
        if task.model is not None:
            argv += ("--model", task.model)
        workspace_args, workspace_permissions = workspace_rules(task, workspace_access)
        # Claude's Edit rule covers Write and anchors at the worker's starting cwd.
        argv += (
            *workspace_args,
            "--allowedTools",
            "Edit(/**)",
            *workspace_permissions,
            *web_permissions,
            *browser_permissions,
        )
        if task.effort != "backend_default":
            argv += ("--effort", task.effort)
        return profile_command(Command(argv, cwd, {"DRY_WORKER_DEPTH": "1"}), task), {
            "policy": "native",
            "context_filter": "partial",
            "requested_tools": list(tools),
            "web": task.web,
            **({"browser": True} if browser is not None else {}),
        }

    async def prepare_command(
        self,
        task: TaskResult,
        cwd: Path,
        *,
        session_id: str | None = None,
        workspace_access: WorkspaceAccess | None = None,
        browser: BrowserBinding | None = None,
    ) -> tuple[Command, dict]:
        command = self.command(
            task,
            cwd,
            session_id=session_id,
            workspace_access=workspace_access,
            **({"browser": browser} if browser is not None else {}),
        )
        if browser is None:
            await self.check_setup(task, cwd)
        else:
            verify_browser_account(task, await self._authenticated_profile(task, cwd))
        return command

    async def check_setup(self, task: TaskResult, cwd: Path) -> None:
        await self._authenticated_profile(task, cwd)

    async def _authenticated_profile(self, task: TaskResult, cwd: Path) -> dict:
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
                return status
        raise WorkerError(
            profile_diagnostic(code, task).model_copy(
                update={"detail": redact_native_detail(detail) if detail else None}
            )
        )

    def parse(self, output: Output, task: TaskResult) -> WorkerResult:
        return parse_json_result(output, task)
