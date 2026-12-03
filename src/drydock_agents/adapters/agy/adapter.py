import json
from pathlib import Path

from drydock_agents.adapters.agy.output import parse_stream_result
from drydock_agents.adapters.agy.plugins.web import url_denies, web_permissions
from drydock_agents.adapters.agy.protocol import confirm_conversation, encode_input
from drydock_agents.adapters.agy.workspace_access import (
    WORKER_ENV,
    existing_permissions,
    scope_rules,
)
from drydock_agents.core.adapter import Adapter, Command, Output, WorkerResult
from drydock_agents.core.profiles import profile_command
from drydock_agents.core.schemas import TaskResult, WorkspaceAccess, response_schema


class AgyAdapter(Adapter):
    login_args = ("acp", "--login")

    async def check_setup(self, task: TaskResult, cwd: Path) -> None:
        await existing_permissions(task, cwd)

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
        permissions = {
            "deny": tuple(
                dict.fromkeys((*existing_deny, "mcp(*)", *url_denies(task.web)))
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
        if rules := scope_rules(task, workspace_access):
            # --add-dir is retained in the original conversation's workspace.
            # Derive the mount permissions from this invocation's settings.
            argv += ("--sandbox",)
            permissions["allow"] = tuple(dict.fromkeys((*existing_allow, *rules)))
        command = Command(
            argv,
            cwd,
            WORKER_ENV,
            encode_input=encode_input,
            accept_input=confirm_conversation(session_id) if session_id else None,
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
            **web_permissions(task.web),
        }

    def parse(self, output: Output, task: TaskResult) -> WorkerResult:
        return parse_stream_result(output, task)

    async def prepare_command(
        self,
        task: TaskResult,
        cwd: Path,
        *,
        session_id: str | None = None,
        workspace_access: WorkspaceAccess | None = None,
    ) -> tuple[Command, dict]:
        rules = scope_rules(task, workspace_access)
        existing_deny, existing_allow = await existing_permissions(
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
