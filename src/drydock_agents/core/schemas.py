import json
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from drydock_agents.core.errors import Diagnostic

TIMEOUT_STEP_SECONDS = 300
TIMEOUT_SECONDS = 900


class Status(StrEnum):
    ACCEPTED = "accepted"
    PREPARING = "preparing"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    TIMED_OUT = "timed_out"


def _utf8(value: str) -> str:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("must be valid UTF-8") from exc
    return value


def _nonblank(value: str) -> str:
    if not value.strip():
        raise ValueError("must contain non-whitespace characters")
    return _utf8(value)


WorkerText = Annotated[str, AfterValidator(_nonblank)]
Utf8Text = Annotated[str, AfterValidator(_utf8)]


def _no_nul(value: str) -> str:
    if "\0" in value:
        raise ValueError("must not contain NUL characters")
    return value


def _absolute_path(value: str) -> str:
    if not Path(value).is_absolute():
        raise ValueError("must be an absolute directory path")
    return value


Argument = Annotated[Utf8Text, AfterValidator(_no_nul)]
AbsoluteDirectory = Annotated[Argument, AfterValidator(_absolute_path)]


class WorkspaceAccess(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    worktree: AbsoluteDirectory
    temp_dir: AbsoluteDirectory | None = None
    runtime_dirs: list[AbsoluteDirectory] = Field(default_factory=list)
    test_argv: list[Argument] | None = Field(default=None, min_length=1)

    @field_validator("test_argv")
    @classmethod
    def executable_required(cls, value: list[str] | None) -> list[str] | None:
        if value is not None and not value[0].strip():
            raise ValueError("must start with a nonblank executable")
        return value


class WorkerRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    task: WorkerText
    context: Utf8Text | None = None
    requirements: list[WorkerText] = Field(default_factory=list)

    def message(self) -> str:
        return self.model_dump_json(
            include={"task", "context", "requirements"},
            exclude_none=True,
            exclude_defaults=True,
        )


class WorkerResponse(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    answer: Utf8Text
    artifacts: list[Utf8Text]


def response_schema() -> str:
    return json.dumps(WorkerResponse.model_json_schema())


def native_session_id(value: object) -> str | None:
    if isinstance(value, str):
        try:
            canonical = str(UUID(value))
            if canonical == value.lower():
                return canonical
        except ValueError:
            pass
    return None


class StartRequest(WorkerRequest):
    backend: str
    model: str | None = None
    effort: str | None = None
    web: bool = False
    browser: bool = Field(
        default=False,
        description="Request browser testing for this round. Requires workspace_access.worktree and workspace_access.test_argv.",
    )
    timeout_s: int = TIMEOUT_SECONDS
    workspace_access: WorkspaceAccess | None = None

    @field_validator("backend", "model", "effort")
    @classmethod
    def nonblank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("must contain non-whitespace characters")
        return value

    @field_validator("timeout_s")
    @classmethod
    def valid_timeout(cls, value: int) -> int:
        if value < TIMEOUT_SECONDS or (value - TIMEOUT_SECONDS) % TIMEOUT_STEP_SECONDS:
            raise ValueError(
                "timeout_s must be 900 + 300 × n, where n is a non-negative integer"
            )
        return value

    @model_validator(mode="after")
    def browser_requires_test_command(self) -> Self:
        if not self.browser:
            return self
        if self.workspace_access is None:
            field = "worktree"
        elif self.workspace_access.test_argv is None:
            field = "test_argv"
        else:
            return self
        raise ValidationError.from_exception_data(
            type(self).__name__,
            [{"type": "missing", "loc": ("workspace_access", field), "input": None}],
        )


class ResumeRequest(StartRequest):
    session_id: str
    workspace: str

    @field_validator("session_id")
    @classmethod
    def full_uuid(cls, value: str) -> str:
        if canonical := native_session_id(value):
            return canonical
        raise ValueError("must be a full native session UUID")

    @field_validator("workspace")
    @classmethod
    def absolute_workspace(cls, value: str) -> str:
        if "\0" in value or not Path(value).is_absolute():
            raise ValueError("must be an absolute workspace path")
        return value


class BackendInfo(BaseModel):
    backend: str
    executable: str | None = None
    version: str | None = None
    installed: bool = False
    enabled: bool = False
    available: bool = False
    reason: str | None = None
    remedy: str | None = None
    # Installation plus version/platform compatibility; native checks run at dispatch.
    feature_support: dict[str, bool] = Field(default_factory=dict)


BrowserAttemptStatus = Literal["passed", "failed", "error", "timed_out", "cancelled"]


class BrowserTestAttempt(BaseModel):
    number: int = Field(ge=1)
    status: BrowserAttemptStatus
    exit_code: int | None = None
    log_path: str | None = None
    artifacts: list[str] = Field(default_factory=list)


class BrowserTestResult(BaseModel):
    status: Literal["not_run", BrowserAttemptStatus] = "not_run"
    attempts: list[BrowserTestAttempt] = Field(default_factory=list)


class UsageCounts(BaseModel):
    """Token counts and optional harness-reported cost for one usage scope."""

    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    cost_usd: float | None = Field(default=None, exclude_if=lambda value: value is None)


class Usage(BaseModel):
    """Normalized usage split into per-round and cumulative session scopes."""

    round: UsageCounts | None = None
    session: UsageCounts | None = None


class RoundError(Diagnostic):
    """Terminal error for a round, including unvalidated raw output when distinct."""

    raw_output: str | None = None


class RoundRequest(BaseModel):
    """Options and settings Drydock requested from the native harness."""

    model: str | None = None
    effort: str
    timeout_s: int
    permissions: dict | None = None


class RoundMetadata(BaseModel):
    """Observed execution metadata reported for one worker round."""

    host: str
    executable: str
    version: str | None = None
    config_dir: str | None = None
    model: str | None = None
    elapsed_s: float | None = None
    exit_code: int | None = None
    exit_signal: int | None = None
    usage: Usage | None = None


class RoundResult(BaseModel):
    """Grouped external result returned by the CLI and MCP."""

    status: Status
    response: WorkerResponse | None = None
    error: RoundError | None = None
    warnings: list[Diagnostic] = Field(default_factory=list)
    browser_test: BrowserTestResult | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    backend: str
    session_id: str | None = None
    workspace: str | None = None
    request: RoundRequest
    metadata: RoundMetadata


def _raw_output(response: str | None, detail: str | None) -> str | None:
    """Return raw output only when non-blank and distinct from error.detail."""
    trimmed = (response or "").strip()
    if not trimmed or trimmed == (detail or "").strip():
        return None
    return response


class TaskResult(BaseModel):
    status: Status
    backend: str
    executable: str
    version: str | None = None
    model: str | None = None
    reported_model: str | None = None
    effort: str
    web: bool
    timeout_s: int
    host: str
    workspace: str | None = None
    config_dir: str | None = None
    session_id: str | None = None
    permissions: dict | None = None
    elapsed_s: float | None = None
    exit_code: int | None = None
    exit_signal: int | None = None
    usage: Usage | None = None
    response: str | None = None
    structured_response: WorkerResponse | None = None
    error: Diagnostic | None = None
    warnings: list[Diagnostic] = Field(default_factory=list)
    browser_test: BrowserTestResult | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    def result(self) -> RoundResult:
        """Convert this task record into the grouped external RoundResult."""
        error = (
            RoundError(
                **self.error.model_dump(),
                raw_output=_raw_output(self.response, self.error.detail),
            )
            if self.error is not None
            else None
        )
        return RoundResult(
            status=self.status,
            response=self.structured_response if error is None else None,
            error=error,
            warnings=list(self.warnings),
            browser_test=self.browser_test,
            backend=self.backend,
            session_id=self.session_id,
            workspace=self.workspace,
            request=RoundRequest(
                model=self.model,
                effort=self.effort,
                timeout_s=self.timeout_s,
                permissions=self.permissions,
            ),
            metadata=RoundMetadata(
                host=self.host,
                executable=self.executable,
                version=self.version,
                config_dir=self.config_dir,
                model=self.reported_model,
                elapsed_s=self.elapsed_s,
                exit_code=self.exit_code,
                exit_signal=self.exit_signal,
                usage=self.usage,
            ),
        )
