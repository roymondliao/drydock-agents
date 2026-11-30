import asyncio
import os
from collections.abc import Mapping
from typing import Literal
from uuid import uuid4

from drydock_agents.core.adapter import Adapter, Output
from drydock_agents.core.discovery import Backend, Discovery
from drydock_agents.core.errors import WorkerError, diagnostic
from drydock_agents.core.execution import run_process
from drydock_agents.core.profiles import profile_diagnostic, select_profile
from drydock_agents.core.schemas import (
    ResumeRequest,
    StartRequest,
    Status,
    TaskResult,
)
from drydock_agents.core.settings import (
    BACKENDS_ENV,
    Settings,
    guard_recursion,
    initialize_enabled_backends,
    load_enabled_backends,
)
from drydock_agents.core.workspace import create_workspace, resume_workspace


class Runner:
    def __init__(self, settings: Settings, backends: Mapping[str, Backend], host: str):
        guard_recursion()
        self.settings = settings
        self._backends = backends
        self._supported = {
            name for name, entry in backends.items() if entry.adapter is not None
        }
        self._enabled_override = os.environ.get(BACKENDS_ENV)
        self.host = host
        self._active: set[asyncio.Task[None]] = set()
        self.closing = False

    @property
    def discovery(self) -> Discovery:
        enabled = load_enabled_backends(
            self._supported, override=self._enabled_override
        )
        return Discovery(self._backends, enabled=enabled)

    def backend_selection(
        self, discovery: Discovery
    ) -> Literal["env", "disk", "unset"]:
        if self._enabled_override is not None:
            return "env"
        return "disk" if discovery.enabled is not None else "unset"

    def initialize_selection(self, selected: list[str]) -> tuple[str, ...]:
        # The process override takes precedence even when it disables every backend.
        if self._enabled_override is not None:
            enabled = self.discovery.enabled
            assert enabled is not None
            return tuple(enabled)
        return initialize_enabled_backends(self._supported, selected)

    async def run(self, request: StartRequest) -> TaskResult:
        discovery = self.discovery
        adapter, executable = discovery.resolve(request.backend)
        if self.closing:
            raise WorkerError(diagnostic("runner_closing"))
        if len(self._active) >= self.settings.max_workers:
            raise WorkerError(diagnostic("worker_limit"))

        resume = request if isinstance(request, ResumeRequest) else None
        result = TaskResult(
            round=None if resume else 1,
            status=Status.ACCEPTED,
            backend=request.backend,
            executable=executable,
            model=request.model,
            effort=request.effort or "backend_default",
            web=request.web,
            timeout_s=request.timeout_s,
            host=self.host,
        )
        worker = asyncio.create_task(
            self._perform(discovery, adapter, result, request.task, resume)
        )
        self._active.add(worker)
        try:
            await worker
            return result
        finally:
            self._active.discard(worker)

    async def shutdown(self) -> None:
        self.closing = True
        workers = tuple(self._active)
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)

    async def _perform(
        self,
        discovery: Discovery,
        adapter: Adapter,
        result: TaskResult,
        prompt: str,
        resume: ResumeRequest | None,
    ) -> None:
        now = asyncio.get_running_loop().time
        started = now()
        deadline = started + result.timeout_s

        def check_deadline() -> None:
            if now() >= deadline:
                raise TimeoutError

        try:
            async with asyncio.timeout_at(deadline):
                result.status = Status.PREPARING
                select_profile(
                    result, create=self.host == "mcp" and discovery.enabled is not None
                )
                result.version = await discovery.version(result.executable, task=result)
                workspace = (
                    resume_workspace(self.settings.workspace_root, resume.workspace)
                    if resume
                    else create_workspace(self.settings.workspace_root, str(uuid4()))
                )
                result.workspace = str(workspace)
                check_deadline()
                command, result.permissions = await adapter.prepare_command(
                    result, workspace, session_id=resume.session_id if resume else None
                )
                check_deadline()
                result.status = Status.RUNNING

                def record_exit(output: Output) -> None:
                    if output.returncode < 0:
                        result.exit_signal = -output.returncode
                    else:
                        result.exit_code = output.returncode

                output = await run_process(command, prompt, on_exit=record_exit)
                outcome = adapter.parse(output, result)
                result.response = outcome.response
                result.session_id = outcome.session_id
                result.model = outcome.model or result.model
                result.usage = outcome.usage
                result.error = outcome.error
                if outcome.error and outcome.error.code == "authentication_failed":
                    result.error = profile_diagnostic(
                        "worker_profile_authentication_failed", result
                    )
                result.warnings.extend(outcome.warnings)
                if resume:
                    self._verify_session(result, resume.session_id)
                result.status = Status.FAILED if result.error else Status.COMPLETED
                check_deadline()
        except TimeoutError:
            result.status = Status.TIMED_OUT
            result.error = diagnostic("execution_timeout", timeout_s=result.timeout_s)
        except WorkerError as exc:
            result.status = Status.FAILED
            result.error = exc.error
        except OSError as exc:
            result.status = Status.FAILED
            result.error = diagnostic(
                "worker_start_failed",
                detail=str(exc),
                host=result.host,
                layer="process",
            )
        except Exception:  # noqa: BLE001 - Return a structured failure to the caller.
            result.status = Status.FAILED
            result.error = diagnostic("runner_failed")
        finally:
            result.elapsed_s = now() - started

    @staticmethod
    def _verify_session(result: TaskResult, requested: str) -> None:
        reported = result.session_id
        if reported is not None and reported.lower() == requested:
            return
        result.session_id = None
        if result.error is None or (
            result.error.code == "session_unavailable" and result.error.detail is None
        ):
            result.error = diagnostic(
                "resume_session_unavailable",
                field="session_id",
                backend=result.backend,
                host=result.host,
                layer="harness",
                detail=f"Expected session {requested}; harness returned {reported!r}.",
            )
