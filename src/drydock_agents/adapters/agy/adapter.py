import json
from pathlib import Path

from drydock_agents.adapters.agy.hooks import require_web_hook_preflight
from drydock_agents.adapters.agy.output import parse_stream_result
from drydock_agents.adapters.agy.plugins.browser import browser_rules
from drydock_agents.adapters.agy.plugins.web import (
    url_denies,
    web_env,
    web_permissions,
)
from drydock_agents.adapters.agy.protocol import confirm_conversation, encode_input
from drydock_agents.adapters.agy.workspace_access import (
    WORKER_ENV,
    existing_permissions,
    scope_rules,
)
from drydock_agents.core.adapter import Adapter, Command, Output, WorkerResult
from drydock_agents.core.browser.policy import browser_workspace
from drydock_agents.core.browser.round import BrowserBinding
from drydock_agents.core.profiles import profile_command
from drydock_agents.core.schemas import TaskResult, WorkspaceAccess, response_schema


class AgyAdapter(Adapter):
    login_args = ("acp", "--login")
    login_status_args = ("login", "--status")

    def command(
        self,
        task: TaskResult,
        cwd: Path,
        *,
        session_id: str | None = None,
        existing_deny: tuple[str, ...] = (),
        existing_allow: tuple[str, ...] = (),
        workspace_access: WorkspaceAccess | None = None,
        browser: BrowserBinding | None = None,
    ) -> tuple[Command, dict]:
        browser_allow: tuple[str, ...] = ()
        browser_deny: tuple[str, ...] = ()
        browser_settings: dict = {}
        if browser is not None:
            workspace_access = browser_workspace(task, cwd, workspace_access, browser)
            browser_allow, browser_deny, browser_settings = browser_rules(
                task, browser, existing_allow
            )
        rules = scope_rules(task, workspace_access)
        # The worktree grant would cover .git too; git writes belong to the
        # main agent, and deny takes precedence over allow in agy.
        git_deny = (
            (f"write_file({workspace_access.worktree.rstrip('/')}/.git)",)
            if rules and workspace_access is not None
            else ()
        )
        permissions = {
            "deny": tuple(
                dict.fromkeys(
                    (
                        *existing_deny,
                        "mcp(*)",
                        *url_denies(task.web),
                        *git_deny,
                        *browser_deny,
                    )
                )
            )
        }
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
        if browser is not None:
            argv += ("--mode=accept-edits",)
        if rules:
            # --add-dir is retained in the original conversation's workspace.
            # Derive the mount permissions from this invocation's settings.
            argv += ("--sandbox",)
            permissions["allow"] = tuple(
                dict.fromkeys((*existing_allow, *rules, *browser_allow))
            )
        command = Command(
            argv,
            cwd,
            WORKER_ENV | web_env(task.web),
            encode_input=encode_input,
            accept_input=confirm_conversation(session_id) if session_id else None,
            session_file=(
                "--settings",
                json.dumps({"permissions": permissions, **browser_settings}),
            ),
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
            **web_permissions(task.web),
            **({"browser": True} if browser is not None else {}),
        }

    def parse(
        self, output: Output, task: TaskResult, *, resume: bool = False
    ) -> WorkerResult:
        return parse_stream_result(output, task)

    async def prepare_command(
        self,
        task: TaskResult,
        cwd: Path,
        *,
        session_id: str | None = None,
        workspace_access: WorkspaceAccess | None = None,
        browser: BrowserBinding | None = None,
    ) -> tuple[Command, dict]:
        rules = scope_rules(task, workspace_access)
        require_web_hook_preflight(task)
        existing_deny, existing_allow = await existing_permissions(
            task,
            cwd,
            include_allow=bool(rules),
            **({"browser": True} if browser is not None else {}),
        )
        return self.command(
            task,
            cwd,
            session_id=session_id,
            existing_deny=existing_deny,
            existing_allow=existing_allow,
            workspace_access=workspace_access,
            **({"browser": browser} if browser is not None else {}),
        )
