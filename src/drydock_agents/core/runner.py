import asyncio
from collections.abc import Mapping
from uuid import uuid4

from drydock_agents.core.adapter import Adapter, Output
from drydock_agents.core.discovery import Backend, Discovery
from drydock_agents.core.errors import WorkerError, diagnostic
from drydock_agents.core.execution import run_process
from drydock_agents.core.schemas import (
    StartRequest,
    Status,
    TaskResult,
)
from drydock_agents.core.settings import Settings, guard_recursion
from drydock_agents.core.workspace import create_workspace


class Runner:
    def __init__(self, settings: Settings, backends: Mapping[str, Backend], host: str):
        guard_recursion()
        self.settings = settings
        self.discovery = Discovery(backends)
        self.host = host
        self._active: set[asyncio.Task[None]] = set()
        self.closing = False

    async def run(self, request: StartRequest) -> TaskResult:
        adapter, executable = self.discovery.resolve(request.backend)
        version = await self.discovery.version(executable)
        if self.closing:
            raise WorkerError(diagnostic("runner_closing"))
        if len(self._active) >= self.settings.max_workers:
            raise WorkerError(diagnostic("worker_limit"))

        result = TaskResult(
            status=Status.ACCEPTED,
            backend=request.backend,
            executable=executable,
            version=version,
            model=request.model,
            effort=request.effort or "backend_default",
            web=request.web,
            timeout_s=request.timeout_s,
            host=self.host,
        )
        worker = asyncio.create_task(self._perform(adapter, result, request.task))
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

    async def _perform(self, adapter: Adapter, result: TaskResult, prompt: str) -> None:
        now = asyncio.get_running_loop().time
        started = now()
        deadline = started + result.timeout_s

        def check_deadline() -> None:
            if now() >= deadline:
                raise TimeoutError

        try:
            async with asyncio.timeout_at(deadline):
                result.status = Status.PREPARING
                workspace = create_workspace(self.settings.workspace_root, str(uuid4()))
                result.workspace = str(workspace)
                check_deadline()
                command, result.permissions = adapter.command(result, workspace)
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
                result.warnings.extend(outcome.warnings)
                result.status = Status.FAILED if outcome.error else Status.COMPLETED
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
