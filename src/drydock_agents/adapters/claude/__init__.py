import json
from importlib.resources import files
from pathlib import Path

from drydock_agents.adapters.claude.output import parse_json_result
from drydock_agents.core.adapter import Adapter, Command, Output, WorkerResult
from drydock_agents.core.errors import WorkerError
from drydock_agents.core.execution import run_process
from drydock_agents.core.profiles import profile_command, profile_diagnostic
from drydock_agents.core.schemas import TaskResult

BASE_TOOLS = ("Read", "Grep", "Glob", "Edit", "Write", "Bash")
WEB_TOOLS = ("WebFetch", "WebSearch")
WEB_PERMISSION_RULES = (*WEB_TOOLS, "Bash(curl *)", "Bash(wget *)")


class ClaudeAdapter(Adapter):
    login_args = ("auth", "login")

    def command(
        self, task: TaskResult, cwd: Path, *, session_id: str | None = None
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
        argv += ("--allowedTools", "Edit(/**)")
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
        self, task: TaskResult, cwd: Path, *, session_id: str | None = None
    ) -> tuple[Command, dict]:
        await self.check_setup(task, cwd)
        return self.command(task, cwd, session_id=session_id)

    async def check_setup(self, task: TaskResult, cwd: Path) -> None:
        query = Command(
            (task.executable, "auth", "status", "--json"),
            cwd,
            {"DRY_WORKER_DEPTH": "1"},
        )
        try:
            output = await run_process(profile_command(query, task))
            status = json.loads(output.stdout)
        except OSError, ValueError:
            status = None
        if isinstance(status, dict):
            if status.get("loggedIn") is False:
                raise WorkerError(
                    profile_diagnostic("worker_profile_authentication_failed", task)
                )
            if output.returncode == 0 and status.get("loggedIn") is True:
                return
        raise WorkerError(
            profile_diagnostic("worker_profile_authentication_unknown", task)
        )

    def parse(self, output: Output, task: TaskResult) -> WorkerResult:
        return parse_json_result(output, task)
