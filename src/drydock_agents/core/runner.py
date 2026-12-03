import asyncio
import json
import os
import signal
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from typing import Literal
from uuid import uuid4

from pydantic import ValidationError

from drydock_agents.core.adapter import Adapter, Output, WorkerResult
from drydock_agents.core.discovery import Backend, Discovery
from drydock_agents.core.errors import (
    WorkerError,
    diagnostic,
    field_path,
    redact_authorization_headers,
    redact_native_detail,
)
from drydock_agents.core.execution import run_process
from drydock_agents.core.profiles import profile_diagnostic, select_profile
from drydock_agents.core.schemas import (
    BrowserTestResult,
    ResumeRequest,
    StartRequest,
    Status,
    TaskResult,
    WorkerResponse,
    native_session_id,
)
from drydock_agents.core.settings import (
    BACKENDS_ENV,
    BackendDefaults,
    Settings,
    guard_recursion,
    initialize_enabled_backends,
    load_backend_defaults,
    load_enabled_backends,
)
from drydock_agents.core.workspace import (
    create_workspace,
    resolve_workspace_access,
    resume_workspace,
)


def _raw_response(candidate: object) -> str:
    text = (
        candidate
        if isinstance(candidate, str)
        else json.dumps(candidate, ensure_ascii=False)
    )
    return text.encode("utf-8", errors="backslashreplace").decode("utf-8")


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

    async def run(
        self,
        request: StartRequest,
        *,
        defaults: BackendDefaults | WorkerError | None = None,
        on_backend_selected: Callable[[str], Awaitable[None]] | None = None,
    ) -> TaskResult:
        discovery = self.discovery
        adapter, executable = discovery.resolve(request.backend)
        if self.closing:
            raise WorkerError(diagnostic("runner_closing"))
        if len(self._active) >= self.settings.max_workers:
            raise WorkerError(diagnostic("worker_limit"))

        if isinstance(defaults, WorkerError):
            raise defaults
        if defaults is None:
            defaults = load_backend_defaults(request.backend)
        result = TaskResult(
            round=None if isinstance(request, ResumeRequest) else 1,
            status=Status.ACCEPTED,
            backend=request.backend,
            executable=executable,
            model=request.model if request.model is not None else defaults.model,
            effort=request.effort
            if request.effort is not None
            else (defaults.effort or "backend_default"),
            web=request.web,
            timeout_s=request.timeout_s,
            host=self.host,
            browser_test=BrowserTestResult() if request.browser else None,
        )
        worker = asyncio.create_task(
            self._perform(discovery, adapter, result, request, on_backend_selected)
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
        request: StartRequest,
        on_backend_selected: Callable[[str], Awaitable[None]] | None,
    ) -> None:
        resume = request if isinstance(request, ResumeRequest) else None
        now = asyncio.get_running_loop().time
        started = now()
        deadline = started + result.timeout_s
        captured = None
        collected = False

        def check_deadline() -> None:
            if now() >= deadline:
                raise TimeoutError

        try:
            async with asyncio.timeout_at(deadline):
                result.status = Status.PREPARING
                if on_backend_selected is not None:
                    try:
                        await on_backend_selected(result.backend)
                    except Exception:
                        # Progress is best effort. Cancellation still propagates.
                        pass
                    check_deadline()
                access = (
                    resolve_workspace_access(request.workspace_access)
                    if request.workspace_access is not None
                    else None
                )
                if request.browser:
                    raise WorkerError(
                        diagnostic(
                            "browser_runtime_unavailable",
                            field="browser",
                            value=True,
                            backend=result.backend,
                            layer="browser",
                        )
                    )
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
                command, permissions = await adapter.prepare_command(
                    result,
                    workspace,
                    session_id=resume.session_id if resume else None,
                    workspace_access=access,
                )
                if access is not None:
                    if access.temp_dir is not None:
                        command = replace(
                            command,
                            env_overrides=(command.env_overrides or {})
                            | {"TMPDIR": access.temp_dir},
                        )
                    permissions = permissions | {
                        "workspace_access": {
                            "worktree": access.worktree,
                            "temp_dir": access.temp_dir,
                            "runtime_dirs": access.runtime_dirs,
                            "test_argv_requested": access.test_argv is not None,
                        }
                    }
                result.permissions = permissions
                prompt = request.message()
                check_deadline()
                result.status = Status.RUNNING

                def record_exit(output: Output) -> None:
                    nonlocal captured
                    captured = output
                    if output.returncode < 0:
                        result.exit_signal = -output.returncode
                    else:
                        result.exit_code = output.returncode

                output = await run_process(command, prompt, on_exit=record_exit)
                outcome = adapter.parse(output, result)
                self._collect_native(result, outcome, output, resume)
                collected = True
                check_deadline()
                if result.error is None:
                    self._validate_response(result, outcome.candidate_response)
                check_deadline()
                result.status = Status.FAILED if result.error else Status.COMPLETED
        except TimeoutError:
            if captured is not None and not collected:
                try:
                    self._collect_native(
                        result, adapter.parse(captured, result), captured, resume
                    )
                except Exception:  # noqa: BLE001 - Native output can be truncated on timeout.
                    result.response = captured.stdout.decode(errors="replace") or None
            result.status = Status.TIMED_OUT
            result.error = diagnostic(
                "execution_timeout",
                timeout_s=result.timeout_s,
                detail=result.error.detail if result.error else None,
            )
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
            if result.error is not None:
                result.structured_response = None
                if result.response is not None:
                    result.response = redact_authorization_headers(result.response)
                incomplete = result.error.code in (
                    "response_schema_invalid",
                    "execution_timeout",
                    "worker_output_invalid",
                ) or (
                    result.error.code == "worker_failed"
                    and result.exit_signal
                    in (signal.SIGINT, signal.SIGTERM, signal.SIGKILL)
                )
                result.error.category = (
                    "incomplete" if incomplete else "execution_failed"
                )
                if result.error.detail is not None:
                    result.error.detail = redact_native_detail(result.error.detail)
            for warning in result.warnings:
                if warning.detail is not None:
                    warning.detail = redact_native_detail(warning.detail)
            result.elapsed_s = now() - started

    def _collect_native(
        self,
        result: TaskResult,
        outcome: WorkerResult,
        output: Output,
        resume: ResumeRequest | None,
    ) -> None:
        raw = (
            outcome.response
            if outcome.response is not None
            else outcome.candidate_response
        )
        result.response = _raw_response(raw) if raw is not None else None
        result.session_id = native_session_id(outcome.session_id)
        result.model = outcome.model or result.model
        result.usage = outcome.usage
        result.error = outcome.error
        if outcome.error and outcome.error.code == "authentication_failed":
            result.error = profile_diagnostic(
                "worker_profile_authentication_failed", result
            ).model_copy(update={"detail": outcome.error.detail})
        if result.error is None and output.returncode:
            result.error = diagnostic(
                "worker_failed",
                layer="process",
                detail=output.stderr.decode(errors="replace").strip()
                or f"Harness exited with return code {output.returncode}.",
            )
        result.warnings.extend(outcome.warnings)
        if resume:
            self._verify_session(result, resume.session_id)
        elif result.error is None and result.session_id is None:
            result.error = diagnostic(
                "session_unavailable", field="session_id", layer="harness"
            )

    @staticmethod
    def _validate_response(result: TaskResult, candidate: object) -> None:
        try:
            response = (
                WorkerResponse.model_validate_json(candidate)
                if isinstance(candidate, str)
                else WorkerResponse.model_validate(candidate)
            )
        except ValidationError as exc:
            issue = exc.errors(include_input=False, include_url=False)[0]
            result.error = diagnostic(
                "response_schema_invalid",
                field=field_path(issue["loc"], root="response"),
                detail=issue["msg"],
                layer="response",
            )
            if candidate is not None:
                result.response = _raw_response(candidate)
            return
        result.structured_response = response
        result.response = response.answer

    @staticmethod
    def _verify_session(result: TaskResult, requested: str) -> None:
        reported = result.session_id
        if reported == requested:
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
