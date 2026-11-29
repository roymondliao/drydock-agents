from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastmcp import Context, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.extensions import ToolCallContinuation, ToolCallOutcome
from fastmcp.utilities.tasks import TASKS_EXTENSION_ID, TaskConfig
from fastmcp_tasks import TasksExtension
from mcp.shared.exceptions import MCPError
from mcp_types import MISSING_REQUIRED_CLIENT_CAPABILITY, CallToolRequestParams
from pydantic import ValidationError, WithJsonSchema

from drydock_agents.core.errors import (
    mcp_tasks_required_message,
    WorkerError,
    validation_error,
)
from drydock_agents.core.runner import Runner
from drydock_agents.core.schemas import (
    TIMEOUT_SECONDS,
    ResumeRequest,
    StartRequest,
)

# Publish typed tool arguments and pass the original JSON values to the shared models.
JsonString = Annotated[Any, WithJsonSchema({"type": "string"})]
JsonOptionalString = Annotated[Any, WithJsonSchema({"type": ["string", "null"]})]
JsonBoolean = Annotated[Any, WithJsonSchema({"type": "boolean"})]
JsonInteger = Annotated[Any, WithJsonSchema({"type": "integer"})]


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
    async def lifespan(self) -> AsyncIterator[None]:
        async with super().lifespan():
            try:
                yield
            finally:
                # EOF must terminate subprocesses before Docket drains its worker.
                await self.runner.shutdown()


def make_server(runner: Runner) -> FastMCP:
    server = FastMCP("dry-worker")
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

    @server.tool(task=TaskConfig(mode="required"))
    async def start(
        task: JsonString,
        backend: JsonString,
        model: JsonOptionalString = None,
        effort: JsonOptionalString = None,
        web: JsonBoolean = False,
        timeout_s: JsonInteger = TIMEOUT_SECONDS,
    ) -> dict:
        """Run a worker as a standard MCP background Task.

        Omit model or effort to use the local harness default for that option.
        Set web=true to allow web tools and Bash curl/wget under native policy.
        Call start once even if the host's Tasks support is unknown. A task handle
        means the dispatch was accepted. Error -32021 means the request was
        rejected before launch: report the missing Tasks capability. For a task
        that permits a CLI fallback, use dry-worker start in the host's background
        CLI. For an MCP-only test, report the error and stop."""
        return await run_round(
            StartRequest,
            task=task,
            backend=backend,
            model=model,
            effort=effort,
            web=web,
            timeout_s=timeout_s,
        )

    @server.tool(task=TaskConfig(mode="required"))
    async def resume(
        task: JsonString,
        backend: JsonString,
        session_id: JsonString,
        workspace: JsonString,
        model: JsonOptionalString = None,
        effort: JsonOptionalString = None,
        web: JsonBoolean = False,
        timeout_s: JsonInteger = TIMEOUT_SECONDS,
    ) -> dict:
        """Send a follow-up to the original session and workspace as a background Task.

        Supply backend, session_id, and workspace from the previous result.
        Model, effort, web, and timeout apply only to this round.
        A missing Tasks capability means no worker started. When fallback is
        authorized, run dry-worker resume in the host's background CLI.
        """
        return await run_round(
            ResumeRequest,
            task=task,
            backend=backend,
            session_id=session_id,
            workspace=workspace,
            model=model,
            effort=effort,
            web=web,
            timeout_s=timeout_s,
        )

    async def run_round(request_type: type[StartRequest], **options: Any) -> dict:
        try:
            request = request_type.model_validate(options)
            return (await runner.run(request)).model_dump(mode="json")
        except ValidationError as exc:
            return {
                "error": validation_error(exc).error.model_dump(
                    mode="json", exclude_none=True
                )
            }
        except WorkerError as exc:
            return {"error": exc.error.model_dump(mode="json", exclude_none=True)}

    return server


async def serve(runner: Runner) -> None:
    await make_server(runner).run_stdio_async(show_banner=False, log_level="ERROR")
