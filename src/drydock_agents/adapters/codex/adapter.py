import json
from pathlib import Path

from drydock_agents.adapters.codex.output import parse_jsonl_result
from drydock_agents.adapters.codex.plugins.browser import require_browser_version
from drydock_agents.adapters.codex.plugins.web import web_search_mode
from drydock_agents.adapters.codex.workspace_access import (
    QUERY_ERRORS,
    query_app_server,
    require_scoped_version,
    round_workspace_args,
)
from drydock_agents.core.adapter import (
    Adapter,
    Command,
    Output,
    WorkerResult,
)
from drydock_agents.core.browser.policy import browser_workspace
from drydock_agents.core.browser.round import BrowserBinding
from drydock_agents.core.errors import WorkerError, diagnostic
from drydock_agents.core.execution import run_process
from drydock_agents.core.profiles import profile_command
from drydock_agents.core.schemas import TaskResult, WorkspaceAccess, response_schema

DRY_FEATURES = (
    "plugins",
    "remote_plugin",
    "plugin_sharing",
    "apps",
    "hooks",
    "browser_use",
    "browser_use_external",
    "computer_use",
    "image_generation",
    "in_app_browser",
    "skill_search",
    "skill_mcp_dependency_install",
    "multi_agent",
    "multi_agent_v2",
)
DRY_SETTINGS = (
    *(f"features.{name}=false" for name in DRY_FEATURES),
    "skills.include_instructions=false",
    "skills.bundled.enabled=false",
    "project_doc_max_bytes=0",
)
WORKER_ENV = {"DRY_WORKER_DEPTH": "1"}


def _config_args(settings: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(arg for setting in settings for arg in ("-c", setting))


async def _mcp_override(task: TaskResult, cwd: Path) -> tuple[str, ...]:
    # Native resolution accounts for layered and proxy server definitions. Its
    # output may include config values. Read only the names and emit no probe data.
    query = Command(
        (task.executable, "mcp", "list", "--json", *_config_args(DRY_SETTINGS)),
        cwd,
        WORKER_ENV,
    )
    detail = "Codex could not list effective MCP endpoints."
    try:
        output = await run_process(profile_command(query, task))
        if output.returncode == 0:
            detail = "Codex did not return a valid effective MCP listing."
            servers = json.loads(output.stdout)
            if isinstance(servers, list) and all(
                isinstance(server, dict)
                and isinstance(server.get("name"), str)
                and isinstance(server.get("enabled"), bool)
                for server in servers
            ):
                entries = ", ".join(
                    f"{json.dumps(name, ensure_ascii=False)}={{enabled=false}}"
                    for name in sorted(
                        {server["name"] for server in servers if server["enabled"]}
                    )
                )
                return (f"mcp_servers={{{entries}}}",) if entries else ()
    except OSError, ValueError:
        pass
    raise WorkerError(diagnostic("codex_dry_config_unavailable", detail=detail))


async def _resume_defaults(
    task: TaskResult, cwd: Path, config_args: tuple[str, ...]
) -> TaskResult:
    # Codex 0.178–0.180 inherit prior turn overrides on resume. Reapply configured
    # profile defaults only for fields the caller and Drydock left unset.
    if not (task.version or "").startswith(("0.178.", "0.179.", "0.180.")) or (
        task.model is not None and task.effort != "backend_default"
    ):
        return task
    try:
        reply = await query_app_server(
            task,
            cwd,
            config_args,
            "config/read",
            {"cwd": str(cwd), "includeLayers": False},
        )
        config = reply["result"]["config"]
        updates = {}
        for field, key, unset in (
            ("model", "model", task.model is None),
            ("effort", "model_reasoning_effort", task.effort == "backend_default"),
        ):
            value = config.get(key)
            if unset and value is not None:
                if not isinstance(value, str) or not value:
                    raise ValueError
                updates[field] = value
        return task.model_copy(update=updates)
    except QUERY_ERRORS as exc:
        raise WorkerError(
            diagnostic(
                "codex_dry_config_unavailable",
                detail="Codex could not read resume defaults.",
            )
        ) from exc


class CodexAdapter(Adapter):
    login_args = ("login",)
    login_status_args = ("login", "status")

    def command(
        self,
        task: TaskResult,
        cwd: Path,
        *,
        session_id: str | None = None,
        mcp_override: tuple[str, ...] = (),
        workspace_args: tuple[str, ...] = (),
    ) -> tuple[Command, dict]:
        argv = (task.executable, "exec", *workspace_args)
        if session_id is not None:
            argv += ("resume",)
        argv += ("--skip-git-repo-check", "--json")
        web_search = web_search_mode(task.web)
        settings = (
            *DRY_SETTINGS,
            f"web_search={json.dumps(web_search)}",
            *mcp_override,
        )
        if task.effort != "backend_default":
            settings += (
                f"model_reasoning_effort={json.dumps(task.effort, ensure_ascii=False)}",
            )
        argv += _config_args(settings)
        if task.model is not None:
            argv += ("--model", task.model)
        if session_id is not None:
            argv += (session_id,)
        command = Command(
            argv + ("-",),
            cwd,
            WORKER_ENV,
            session_file=("--output-schema", response_schema()),
            session_file_index=-2 if session_id is not None else -1,
        )
        return profile_command(command, task), {
            "policy": "native",
            "context_filter": "partial",
            "context_limitations": ["global_agents_instructions"],
            "web": task.web,
            "web_search": web_search,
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
        if browser is not None:
            require_browser_version(task)
            workspace_access = browser_workspace(task, cwd, workspace_access, browser)
        if workspace_access is not None:
            require_scoped_version(task)
        mcp_override = await _mcp_override(task, cwd)
        config_args = _config_args((*DRY_SETTINGS, *mcp_override))
        if session_id is not None:
            task = await _resume_defaults(task, cwd, config_args)
        workspace_args = await round_workspace_args(
            task,
            cwd,
            session_id=session_id,
            access=workspace_access,
            config_args=config_args,
            **({"browser": browser} if browser is not None else {}),
        )
        command, permissions = self.command(
            task,
            cwd,
            session_id=session_id,
            mcp_override=mcp_override,
            workspace_args=workspace_args,
        )
        if browser is not None:
            permissions["browser"] = True
        return command, permissions

    def parse(
        self, output: Output, task: TaskResult, *, resume: bool = False
    ) -> WorkerResult:
        return parse_jsonl_result(output, task)
