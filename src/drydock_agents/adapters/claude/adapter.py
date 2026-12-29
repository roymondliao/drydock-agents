import json
from importlib.resources import files
from pathlib import Path

from drydock_agents.adapters.claude.output import parse_json_result
from drydock_agents.adapters.claude.plugins.browser import browser_settings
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
from drydock_agents.core.profiles import profile_command
from drydock_agents.core.schemas import TaskResult, WorkspaceAccess, response_schema

BASE_TOOLS = ("Read", "Grep", "Glob", "Edit", "Write", "Bash")


class ClaudeAdapter(Adapter):
    login_args = ("auth", "login")
    login_status_args = ("auth", "status")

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
        return self.command(
            task,
            cwd,
            session_id=session_id,
            workspace_access=workspace_access,
            browser=browser,
        )

    def parse(
        self, output: Output, task: TaskResult, *, resume: bool = False
    ) -> WorkerResult:
        return parse_json_result(output, task, resume=resume)
