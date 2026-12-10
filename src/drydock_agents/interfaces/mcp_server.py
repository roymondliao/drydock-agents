import asyncio
import json
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastmcp import Context, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.extensions import ToolCallContinuation, ToolCallOutcome
from fastmcp.tools import Tool, ToolResult
from fastmcp.utilities.tasks import TASKS_EXTENSION_ID, TaskConfig
from fastmcp_tasks import TasksExtension
from mcp.shared.exceptions import MCPError
from mcp_types import (
    CLIENT_CAPABILITIES_META_KEY,
    MISSING_REQUIRED_CLIENT_CAPABILITY,
    CallToolRequestParams,
    ElicitRequest,
    ElicitRequestFormParams,
    ElicitResult,
    InputRequiredResult,
)
from mcp_types.version import MODERN_PROTOCOL_VERSIONS
from pydantic import BaseModel, Field, ValidationError

from drydock_agents.core.errors import (
    Diagnostic,
    mcp_tasks_required_message,
    WorkerError,
    validation_error,
)
from drydock_agents.core.issue_logs import (
    AddReportUpdate,
    CreateReport,
    ReportError,
    ReportReceipt,
    add_report_update,
    create_report,
)
from drydock_agents.core.settings import BackendDefaults, load_backend_defaults
from drydock_agents.core.runner import Runner
from drydock_agents.core.schemas import (
    ResumeRequest,
    StartRequest,
)
from drydock_agents.interfaces.dispatch_skill import dispatch_skill_provider
from drydock_agents.interfaces.worker_display import (
    backend_progress,
    worker_display_name,
)

SELECTION_FORM = "worker-selection"


class WorkerSelection(BaseModel):
    selection_source: Literal["env", "disk", "unset"]
    enabled_backends: list[str] | None
    available_backends: list[str]


class WorkerConfiguration(BaseModel):
    status: Literal[
        "configured",
        "form_unsupported",
        "no_candidates",
        "decline",
        "cancel",
        "invalid_response",
        "choices_changed",
    ]
    enabled_backends: list[str] | None = None
    message: str | None = None


class _AccountDefaults(BaseModel):
    values: BackendDefaults = BackendDefaults()
    error: Diagnostic | None = None


class _IssueLogTool(Tool):
    operation: Callable[[object], ReportReceipt] = Field(exclude=True)

    async def run(self, arguments: dict[str, Any]) -> ToolResult:
        try:
            receipt = await asyncio.to_thread(self.operation, arguments)
        except ReportError as exc:
            return ToolResult(structured_content=exc.payload(), is_error=True)
        return ToolResult(structured_content=receipt.model_dump(mode="json"))


def _supports_form(ctx: Context) -> bool:
    request = ctx.request_context
    if request is None or request.protocol_version not in MODERN_PROTOCOL_VERSIONS:
        return False
    capabilities = (request.meta or {}).get(CLIENT_CAPABILITIES_META_KEY)
    elicitation = (
        capabilities.get("elicitation") if isinstance(capabilities, dict) else None
    )
    return isinstance(elicitation, dict) and (
        not elicitation or isinstance(elicitation.get("form"), dict)
    )


def _selection_form(available: list[str]) -> InputRequiredResult:
    return InputRequiredResult(
        # FastMCP seals the offered IDs and binds them to this tool call.
        request_state=json.dumps(available),
        input_requests={
            SELECTION_FORM: ElicitRequest(
                params=ElicitRequestFormParams(
                    message=(
                        "Choose the workers to enable. Confirming saves the enabled worker "
                        "list shared by the CLI and MCP hosts for this OS account."
                    ),
                    requested_schema={
                        "type": "object",
                        "properties": {
                            "enabled_backends": {
                                "type": "array",
                                "title": "Workers to enable",
                                "minItems": 1,
                                "items": {
                                    "anyOf": [
                                        {
                                            "const": name,
                                            "title": worker_display_name(name),
                                        }
                                        for name in available
                                    ]
                                },
                            }
                        },
                        "required": ["enabled_backends"],
                    },
                )
            )
        },
    )


class _WorkerTasks(TasksExtension):
    def __init__(self, runner: Runner):
        super().__init__(url="memory://", concurrency=runner.settings.max_workers)
        self.runner = runner

    async def intercept_tool_call(
        self,
        params: CallToolRequestParams,
        context: Context,
        call_next: ToolCallContinuation,
    ) -> ToolCallOutcome:
        request = context.request_context
        if (
            params.name in ("start", "resume")
            and request is not None
            and request.protocol_version in MODERN_PROTOCOL_VERSIONS
            and context.client_extension_settings(TASKS_EXTENSION_ID) is not None
        ):
            # Keep the account defaults with the queued task. The worker may
            # run after the caller receives a handle and the file changes.
            arguments = dict(params.arguments or {})
            snapshot = _AccountDefaults()
            if isinstance(backend := arguments.get("backend"), str):
                try:
                    snapshot = _AccountDefaults(values=load_backend_defaults(backend))
                except WorkerError as exc:
                    snapshot = _AccountDefaults(error=exc.error)
            # Queue the wire arguments as data so FastMCP's callable validation
            # sees only the internal envelope. The Core model validates the data.
            params = params.model_copy(
                update={
                    "arguments": {
                        "round_arguments": arguments,
                        "account_defaults": snapshot.model_dump(mode="json"),
                    }
                }
            )
        try:
            return await super().intercept_tool_call(params, context, call_next)
        except MCPError as exc:
            if (
                params.name in ("start", "resume")
                and exc.code == MISSING_REQUIRED_CLIENT_CAPABILITY
                and isinstance(exc.data, dict)
                and exc.data.get("requiredCapabilities")
                == {"extensions": {TASKS_EXTENSION_ID: {}}}
            ):
                raise MCPError(
                    code=exc.code,
                    message=mcp_tasks_required_message(
                        "resume" if params.name == "resume" else "start"
                    ),
                    data=exc.data,
                ) from exc
            raise

    @asynccontextmanager
    async def lifespan(self) -> AsyncGenerator[None]:
        async with super().lifespan():
            try:
                yield
            finally:
                # EOF must terminate subprocesses before Docket drains its worker.
                await self.runner.shutdown()


def make_server(runner: Runner) -> FastMCP:
    server = FastMCP("dry-worker", providers=[dispatch_skill_provider()])
    server.add_extension(_WorkerTasks(runner))

    @server.tool
    async def list_backends() -> list[dict]:
        """Report installed harnesses, enabled backends, and dispatch availability."""
        try:
            discovered = await runner.discovery.list_backends()
        except WorkerError as exc:
            issue = exc.error
            raise ToolError(f"[{issue.code}] {issue.message} {issue.remedy}") from exc
        return [backend.model_dump(mode="json") for backend in discovered]

    @server.tool(task=False, annotations={"readOnlyHint": True})
    def get_worker_selection() -> WorkerSelection:
        """Read the worker selection source, enabled IDs and currently available IDs.

        Only selection_source=unset qualifies for first-use configuration.
        A null enabled_backends means unset; an empty array disables all workers.
        """
        try:
            discovery = runner.discovery
        except WorkerError as exc:
            issue = exc.error
            raise ToolError(f"[{issue.code}] {issue.message} {issue.remedy}") from exc
        return WorkerSelection(
            selection_source=runner.backend_selection(discovery),
            enabled_backends=list(discovery.enabled)
            if discovery.enabled is not None
            else None,
            available_backends=discovery.available_backends(),
        )

    @server.tool(task=False)
    async def configure_workers(
        ctx: Context,
    ) -> WorkerConfiguration | InputRequiredResult:
        """Ask the user once to enable workers for this OS account.

        Call only for a new dispatch when get_worker_selection reports unset.
        This foreground call only saves the selection. The host must fulfill the
        form and retry this call with inputResponses and the echoed requestState.
        Dispatch separately with start once configuration returns configured.
        """
        state, responses = ctx.request_state, ctx.input_responses
        selected = None
        if state is not None or responses is not None:
            response = (responses or {}).get(SELECTION_FORM)
            if (
                state is not None
                and responses is not None
                and (
                    responses.keys() == {SELECTION_FORM}
                    and isinstance(response, ElicitResult)
                )
            ):
                if response.action in ("decline", "cancel"):
                    return WorkerConfiguration(status=response.action)
                content = response.content or {}
                names = content.get("enabled_backends")
                if (
                    content.keys() == {"enabled_backends"}
                    and isinstance(names, list)
                    and names
                    and set(names).issubset(json.loads(state))
                    and len(set(names)) == len(names)
                ):
                    selected = names
            if selected is None:
                return WorkerConfiguration(
                    status="invalid_response",
                    message="Select one or more of the offered workers.",
                )

        try:
            discovery = runner.discovery
            if discovery.enabled is not None:
                return WorkerConfiguration(
                    status="configured", enabled_backends=list(discovery.enabled)
                )
            available = discovery.available_backends()
            if not available:
                return WorkerConfiguration(
                    status="no_candidates",
                    message="Install Claude Code, Codex, or Antigravity CLI and make it visible on the MCP server's PATH.",
                )
            if not _supports_form(ctx):
                return WorkerConfiguration(
                    status="form_unsupported",
                    message="This MCP request does not support worker selection forms. Run dry-worker init in your terminal.",
                )
            if selected is None:
                return _selection_form(available)
            if not set(selected).issubset(available):
                return WorkerConfiguration(
                    status="choices_changed",
                    message="A selected worker is no longer on PATH. Check the installation and request setup again.",
                )
            enabled = runner.initialize_selection(selected)
            return WorkerConfiguration(
                status="configured", enabled_backends=list(enabled)
            )
        except WorkerError as exc:
            issue = exc.error
            raise ToolError(f"[{issue.code}] {issue.message} {issue.remedy}") from exc

    async def start(
        round_arguments: dict[str, Any],
        account_defaults: dict,
        ctx: Context,
    ) -> dict:
        """Run a worker as a standard MCP background Task.

        Omit model or effort to use the saved worker preference for that field,
        or the native harness default when no preference is saved.
        Context and requirements apply only to this round. A completed worker
        result has a format-validated response with the answer and its artifacts.
        Use workspace_access for this round's authorized absolute directories.
        Set browser=true with a worktree and test_argv to run the fixed test command
        in that worktree with the runner's host permissions.
        Set web=true to allow web tools and Bash curl/wget under native policy.
        Call start once even if the host's Tasks support is unknown. A task handle
        means the dispatch was accepted. Error -32021 means the request was
        rejected before launch: report the missing Tasks capability. For a task
        that permits a CLI fallback, use dry-worker start in the host's background
        CLI. For an MCP-only test, report the error and stop."""
        return await run_round(StartRequest, round_arguments, account_defaults, ctx)

    async def resume(
        round_arguments: dict[str, Any],
        account_defaults: dict,
        ctx: Context,
    ) -> dict:
        """Send a follow-up to the original session and workspace as a background Task.

        Supply backend, session_id, and workspace from the previous result.
        Send only the new task and any context or requirements for this round.
        Explicit options apply only to this round. Omitted model and effort
        each use the saved preference or native default.
        Supply workspace_access again for directories needed in this round.
        Set browser=true again with a worktree and test_argv to run this round's fixed
        test command with the runner's host permissions.
        A missing Tasks capability means no worker started. When fallback is
        authorized, run dry-worker resume in the host's background CLI.
        """
        return await run_round(ResumeRequest, round_arguments, account_defaults, ctx)

    async def run_round(
        request_type: type[StartRequest],
        round_arguments: dict[str, Any],
        account_defaults: dict,
        ctx: Context,
    ) -> dict:
        async def report_backend(backend: str) -> None:
            await ctx.report_progress(0, message=backend_progress(backend))

        try:
            request = request_type.model_validate(round_arguments)
            snapshot = _AccountDefaults.model_validate(account_defaults)
            defaults = (
                WorkerError(snapshot.error) if snapshot.error else snapshot.values
            )
            result = await runner.run(
                request, defaults=defaults, on_backend_selected=report_backend
            )
            return result.result().model_dump(mode="json")
        except ValidationError as exc:
            return {
                "error": validation_error(exc).error.model_dump(
                    mode="json", exclude_none=True
                )
            }
        except WorkerError as exc:
            return {"error": exc.error.model_dump(mode="json", exclude_none=True)}

    for operation, request_type in ((start, StartRequest), (resume, ResumeRequest)):
        tool = Tool.from_function(operation, task=TaskConfig(mode="required"))
        tool.parameters = request_type.model_json_schema()
        server.add_tool(tool)

    server.add_tool(
        _IssueLogTool(
            name="report_issue",
            description=(
                "Create a local Drydock bug report under this OS account's bug-reports "
                "directory. Answer all four fields: what_happened, impact, action_taken, "
                "and evidence_location (backend, native session_id or explicit null with "
                "reference). Returns report_id and path for later follow-ups."
            ),
            parameters=CreateReport.model_json_schema(),
            task_config=TaskConfig(mode="forbidden"),
            operation=create_report,
        )
    )
    server.add_tool(
        _IssueLogTool(
            name="add_issue_update",
            description=(
                "Append a timestamped follow-up to an existing local Drydock bug report. "
                "Provide report_id and at least one of what_happened, impact, "
                "action_taken, or evidence_location. Omit unchanged questions instead of "
                "passing null."
            ),
            parameters=AddReportUpdate.model_json_schema(),
            task_config=TaskConfig(mode="forbidden"),
            operation=add_report_update,
        )
    )
    return server


async def serve(runner: Runner) -> None:
    await make_server(runner).run_stdio_async(show_banner=False, log_level="ERROR")
