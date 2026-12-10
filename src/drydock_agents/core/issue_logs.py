import errno
import fcntl
import os
import re
import stat
from collections.abc import Generator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal, Self
from uuid import uuid4

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_core import ErrorDetails, PydanticCustomError

from drydock_agents.core import profiles
from drydock_agents.core.schemas import native_session_id

ReportErrorCode = Literal[
    "invalid_report_input",
    "invalid_report",
    "report_not_found",
    "report_storage_failed",
]

ReportFieldReason = Literal[
    "required",
    "wrong_type",
    "blank",
    "invalid_format",
    "unknown_field",
    "at_least_one_question",
]

_INVALID_REPORT_MESSAGE = "Check the report fields and submit again."
_REPORT_NOT_FOUND_MESSAGE = "The requested issue report does not exist."
_REPORT_STORAGE_FAILED_MESSAGE = "Could not access or save the local issue report."
_MAX_ID_ATTEMPTS = 64
_REPORT_ID_PATTERN = re.compile(
    r"\A([0-9]{8}T[0-9]{6}Z)-([0-9a-f]{12})\Z",
    re.ASCII,
)

_QUESTION_FIELDS = (
    "what_happened",
    "impact",
    "action_taken",
    "evidence_location",
)
_QUESTION_TITLES = (
    ("what_happened", "1. 發生了什麼？"),
    ("impact", "2. 造成什麼影響？"),
    ("action_taken", "3. main agent 如何處理？"),
    ("evidence_location", "4. 這個問題的原始紀錄在哪？"),
)


def _is_valid_utf8(value: str) -> bool:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _require_utc(timestamp: datetime) -> datetime:
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return timestamp.astimezone(UTC)


def parse_report_id(value: str) -> datetime | None:
    """Validate report_id format and calendar time, returning its UTC creation datetime."""
    match = _REPORT_ID_PATTERN.match(value)
    if match is None:
        return None
    try:
        return datetime.strptime(match.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None


def format_report_id(created_at: datetime, short_id: str | None = None) -> str:
    """Build a report_id from a UTC timestamp and 12 lowercase hex characters."""
    utc_time = _require_utc(created_at)
    suffix = uuid4().hex[:12] if short_id is None else short_id
    report_id = f"{utc_time:%Y%m%dT%H%M%SZ}-{suffix}"
    if parse_report_id(report_id) is None:
        raise ValueError("invalid report_id components")
    return report_id


def _validate_report_text(value: object) -> str:
    if not isinstance(value, str):
        raise PydanticCustomError("wrong_type", "must be a string")
    if not _is_valid_utf8(value):
        raise PydanticCustomError("invalid_format", "must be valid UTF-8")
    if not value.strip():
        raise PydanticCustomError("blank", "must contain non-whitespace characters")
    return value


def _validate_backend(value: object) -> str:
    text = _validate_report_text(value)
    if "\n" in text or "\r" in text or "\0" in text:
        raise PydanticCustomError("invalid_format", "must be a single line")
    return text


def _validate_report_id(value: object) -> str:
    text = _validate_report_text(value)
    if parse_report_id(text) is None:
        raise PydanticCustomError("invalid_format", "must be a valid report_id")
    return text


def _validate_session_id(value: object) -> str | None:
    if value is None:
        return None
    text = _validate_report_text(value)
    canonical = native_session_id(text)
    if canonical is None:
        raise PydanticCustomError("invalid_format", "must be a valid UUID")
    return canonical


def _non_nullable_optional_schema(schema: dict[str, Any]) -> None:
    """Express omittable non-null fields cleanly in JSON Schema for MCP clients."""
    any_of = schema.get("anyOf")
    if isinstance(any_of, list):
        non_null = [item for item in any_of if item != {"type": "null"}]
        if len(non_null) == 1 and isinstance(non_null[0], dict):
            schema.pop("anyOf")
            schema.pop("default", None)
            schema.update(non_null[0])


ReportText = Annotated[str, BeforeValidator(_validate_report_text)]
BackendName = Annotated[str, BeforeValidator(_validate_backend)]
ReportId = Annotated[str, BeforeValidator(_validate_report_id)]
SessionId = Annotated[str | None, BeforeValidator(_validate_session_id)]


class EvidenceLocation(BaseModel):
    """Worker identity and reference clues for locating raw round evidence."""

    model_config = ConfigDict(strict=True, extra="forbid")
    backend: BackendName
    session_id: SessionId
    reference: ReportText | None = Field(
        default=None, json_schema_extra=_non_nullable_optional_schema
    )

    @field_validator("reference", mode="before")
    @classmethod
    def _reject_null_reference(cls, value: object) -> object:
        if value is None:
            raise PydanticCustomError("wrong_type", "must be a string")
        return value

    @model_validator(mode="after")
    def _require_reference_when_no_session(self) -> Self:
        if self.session_id is None and self.reference is None:
            raise PydanticCustomError(
                "reference_required",
                "reference is required when session_id is null",
            )
        return self


class CreateReport(BaseModel):
    """Validated payload for creating a new worker issue report."""

    model_config = ConfigDict(strict=True, extra="forbid")
    what_happened: ReportText
    impact: ReportText
    action_taken: ReportText
    evidence_location: EvidenceLocation


class AddReportUpdate(BaseModel):
    """Validated payload for appending one or more updated questions to a report."""

    model_config = ConfigDict(strict=True, extra="forbid")
    report_id: ReportId
    what_happened: ReportText | None = Field(
        default=None, json_schema_extra=_non_nullable_optional_schema
    )
    impact: ReportText | None = Field(
        default=None, json_schema_extra=_non_nullable_optional_schema
    )
    action_taken: ReportText | None = Field(
        default=None, json_schema_extra=_non_nullable_optional_schema
    )
    evidence_location: EvidenceLocation | None = Field(
        default=None, json_schema_extra=_non_nullable_optional_schema
    )

    @field_validator("what_happened", "impact", "action_taken", mode="before")
    @classmethod
    def _reject_null_text(cls, value: object) -> object:
        if value is None:
            raise PydanticCustomError("wrong_type", "must be a string")
        return value

    @field_validator("evidence_location", mode="before")
    @classmethod
    def _reject_non_object_evidence(cls, value: object) -> object:
        if isinstance(value, (dict, EvidenceLocation)):
            return value
        raise PydanticCustomError("wrong_type", "must be an object")

    @model_validator(mode="after")
    def _require_at_least_one_question(self) -> Self:
        if (
            self.what_happened is None
            and self.impact is None
            and self.action_taken is None
            and self.evidence_location is None
        ):
            raise PydanticCustomError(
                "at_least_one_question",
                "at least one question must be provided",
            )
        return self


class ReportReceipt(BaseModel):
    """Receipt returned after creating or updating a local issue report."""

    model_config = ConfigDict(strict=True, extra="forbid")
    report_id: str
    path: str


class ReportFieldError(BaseModel):
    """Field path and stable machine-readable reason for a validation failure."""

    model_config = ConfigDict(strict=True, extra="forbid")
    path: str
    reason: ReportFieldReason


class ReportErrorDetail(BaseModel):
    """Structured error object shared by CLI stdout and MCP structuredContent."""

    model_config = ConfigDict(strict=True, extra="forbid")
    code: ReportErrorCode
    message: str
    fields: list[ReportFieldError] = Field(default_factory=list)


class ReportError(Exception):
    """Structured failure raised by issue log validation and storage operations."""

    def __init__(
        self,
        code: ReportErrorCode,
        message: str,
        fields: Sequence[ReportFieldError] = (),
    ) -> None:
        self.error = ReportErrorDetail(
            code=code,
            message=message,
            fields=list(fields),
        )
        super().__init__(message)

    @property
    def code(self) -> ReportErrorCode:
        return self.error.code

    @property
    def message(self) -> str:
        return self.error.message

    @property
    def fields(self) -> list[ReportFieldError]:
        return self.error.fields

    @property
    def exit_code(self) -> int:
        return 2 if self.code in ("invalid_report_input", "invalid_report") else 1

    def payload(self) -> dict[str, object]:
        return {"error": self.error.model_dump()}


def _safe_path(loc: tuple[int | str, ...]) -> str:
    if not loc:
        return "$"
    parts = [
        str(part).encode("utf-8", errors="replace").decode("utf-8") for part in loc
    ]
    return ".".join(parts)


def _map_issue(issue: ErrorDetails) -> ReportFieldError:
    issue_type = issue["type"]
    loc = issue["loc"]
    if issue_type == "reference_required":
        return ReportFieldError(path="evidence_location.reference", reason="required")
    if issue_type == "at_least_one_question":
        return ReportFieldError(path="$", reason="at_least_one_question")
    if issue_type == "missing":
        reason: ReportFieldReason = "required"
    elif issue_type == "extra_forbidden":
        reason = "unknown_field"
    elif issue_type == "blank":
        reason = "blank"
    elif issue_type == "invalid_format":
        reason = "invalid_format"
    else:
        reason = "wrong_type"
    return ReportFieldError(path=_safe_path(loc), reason=reason)


def _append_unique(
    errors: list[ReportFieldError],
    seen: set[tuple[str, ReportFieldReason]],
    item: ReportFieldError,
) -> None:
    key = (item.path, item.reason)
    if key not in seen:
        seen.add(key)
        errors.append(item)


def _sanitize_dict_keys(
    data: Mapping[object, object],
    errors: list[ReportFieldError],
    seen: set[tuple[str, ReportFieldReason]],
    *,
    prefix: str = "",
) -> Mapping[object, object]:
    if all(isinstance(key, str) and _is_valid_utf8(key) for key in data):
        return data
    cleaned: dict[object, object] = {}
    for key, value in data.items():
        if isinstance(key, str) and _is_valid_utf8(key):
            cleaned[key] = value
        else:
            safe_key = str(key).encode("utf-8", errors="replace").decode("utf-8")
            path = f"{prefix}.{safe_key}" if prefix else safe_key
            _append_unique(
                errors, seen, ReportFieldError(path=path, reason="unknown_field")
            )
    return cleaned


def _validate_model[T: BaseModel](
    model_type: type[T],
    payload: object,
    *,
    require_question: bool = False,
) -> T:
    if not isinstance(payload, dict):
        raise ReportError(
            "invalid_report",
            _INVALID_REPORT_MESSAGE,
            [ReportFieldError(path="$", reason="wrong_type")],
        )
    errors: list[ReportFieldError] = []
    seen: set[tuple[str, ReportFieldReason]] = set()
    cleaned = _sanitize_dict_keys(payload, errors, seen)
    evidence = cleaned.get("evidence_location")
    if isinstance(evidence, dict):
        cleaned_evidence = _sanitize_dict_keys(
            evidence, errors, seen, prefix="evidence_location"
        )
        if cleaned_evidence is not evidence:
            cleaned = {**cleaned, "evidence_location": cleaned_evidence}
    try:
        model = model_type.model_validate(cleaned)
    except ValidationError as exc:
        for issue in exc.errors():
            _append_unique(errors, seen, _map_issue(issue))
        # Preserve independent cross-field checks even when sibling field errors
        # prevented Pydantic model validators from running.
        if require_question and not any(field in payload for field in _QUESTION_FIELDS):
            _append_unique(
                errors,
                seen,
                ReportFieldError(path="$", reason="at_least_one_question"),
            )
        if (
            isinstance(evidence, dict)
            and "session_id" in evidence
            and evidence["session_id"] is None
            and "reference" not in evidence
        ):
            _append_unique(
                errors,
                seen,
                ReportFieldError(path="evidence_location.reference", reason="required"),
            )
        raise ReportError("invalid_report", _INVALID_REPORT_MESSAGE, errors) from None
    if errors:
        raise ReportError("invalid_report", _INVALID_REPORT_MESSAGE, errors)
    return model


def validate_create_report(payload: object) -> CreateReport:
    """Validate a decoded JSON payload for creating a report, collecting all independent errors."""
    return _validate_model(CreateReport, payload)


def validate_add_report_update(payload: object) -> AddReportUpdate:
    """Validate a decoded JSON payload for appending an update, collecting all independent errors."""
    return _validate_model(AddReportUpdate, payload, require_question=True)


def _render_blockquote(text: str, *, indent: str = "") -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(
        f"{indent}> {line}" if line else f"{indent}>" for line in normalized.split("\n")
    )


def _render_evidence_location(evidence: EvidenceLocation) -> str:
    lines = [
        f"- backend: {evidence.backend}",
        f"- session_id: {evidence.session_id if evidence.session_id is not None else 'null'}",
    ]
    if evidence.reference is not None:
        lines.append("- reference:")
        lines.append(_render_blockquote(evidence.reference, indent="  "))
    return "\n".join(lines)


def _render_question_body(field: str, value: str | EvidenceLocation) -> str:
    if field == "evidence_location":
        assert isinstance(value, EvidenceLocation)
        return _render_evidence_location(value)
    assert isinstance(value, str)
    return _render_blockquote(value)


def render_report(report_id: str, report: CreateReport) -> str:
    """Render a newly created bug report as UTF-8 LF Markdown."""
    if parse_report_id(report_id) is None:
        raise ValueError("invalid report_id")
    sections = [f"# Bug report {report_id}"]
    values: dict[str, str | EvidenceLocation] = {
        "what_happened": report.what_happened,
        "impact": report.impact,
        "action_taken": report.action_taken,
        "evidence_location": report.evidence_location,
    }
    for field, title in _QUESTION_TITLES:
        sections.append(f"## {title}\n{_render_question_body(field, values[field])}")
    return "\n\n".join(sections) + "\n"


def render_report_update(update: AddReportUpdate, updated_at: datetime) -> str:
    """Render an appendable update block with leading separator blank line and UTC timestamp."""
    utc_time = _require_utc(updated_at)
    sections = [f"## 補充 {utc_time:%Y-%m-%dT%H:%M:%SZ}"]
    values: dict[str, str | EvidenceLocation | None] = {
        "what_happened": update.what_happened,
        "impact": update.impact,
        "action_taken": update.action_taken,
        "evidence_location": update.evidence_location,
    }
    for field, title in _QUESTION_TITLES:
        value = values[field]
        if value is not None:
            sections.append(f"### {title}\n{_render_question_body(field, value)}")
    if len(sections) == 1:
        raise ValueError("update must include at least one question")
    return "\n" + "\n\n".join(sections) + "\n"


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _next_short_id() -> str:
    return uuid4().hex[:12]


def _month_dir_name(created_at: datetime) -> str:
    return f"{_require_utc(created_at):%Y-%m}"


def _require_private_dir_stat(info: os.stat_result) -> None:
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or (info.st_mode & 0o077) != 0
        or (info.st_mode & 0o700) != 0o700
    ):
        raise OSError("Expected an accessible owner-only directory")


def _require_private_file_stat(info: os.stat_result) -> None:
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o600
    ):
        raise OSError("Expected an owner-only regular file with mode 0600")


@contextmanager
def _private_dir_fd(
    name: str | Path,
    *,
    dir_fd: int | None = None,
    create: bool,
) -> Generator[int]:
    if create:
        try:
            if dir_fd is None:
                os.mkdir(name, 0o700)
            else:
                os.mkdir(name, 0o700, dir_fd=dir_fd)
        except FileExistsError:
            pass
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(name, flags) if dir_fd is None else os.open(name, flags, dir_fd=dir_fd)
    try:
        _require_private_dir_stat(os.fstat(fd))
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _private_report_fd(filename: str, *, dir_fd: int) -> Generator[int]:
    fd = os.open(
        filename,
        os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
        dir_fd=dir_fd,
    )
    try:
        _require_private_file_stat(os.fstat(fd))
        yield fd
    finally:
        os.close(fd)


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    written = 0
    while written < len(view):
        written += os.write(fd, view[written:])


def _read_all(fd: int) -> bytes:
    chunks: list[bytes] = []
    while chunk := os.read(fd, 65536):
        chunks.append(chunk)
    return b"".join(chunks)


def _fsync_dir(dir_fd: int) -> None:
    try:
        os.fsync(dir_fd)
    except OSError as exc:
        if exc.errno not in (errno.EINVAL, errno.EBADF, errno.EROFS):
            raise


def _unlink_quietly(dir_fd: int, name: str) -> None:
    try:
        os.unlink(name, dir_fd=dir_fd)
    except FileNotFoundError:
        pass


def _write_private_temp(dir_fd: int, data: bytes) -> str:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    temp_name = f".tmp-{uuid4().hex}.md"
    fd = os.open(temp_name, flags, 0o600, dir_fd=dir_fd)
    try:
        try:
            os.fchmod(fd, 0o600)
            _write_all(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
    except BaseException:
        try:
            _unlink_quietly(dir_fd, temp_name)
        except OSError:
            pass
        raise
    return temp_name


@contextmanager
def _staged_temp_file(dir_fd: int, data: bytes) -> Generator[str]:
    temp_name = _write_private_temp(dir_fd, data)
    try:
        yield temp_name
    finally:
        try:
            _unlink_quietly(dir_fd, temp_name)
        except OSError:
            pass


def _unlock_quietly(fd: int) -> None:
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass


@contextmanager
def _locked_reports_root(*, create: bool) -> Generator[tuple[int, Path]]:
    try:
        profile_root = profiles.profile_root()
        if not profile_root.is_absolute():
            raise OSError("OS account home must be absolute")
    except (KeyError, OSError) as exc:
        raise ReportError(
            "report_storage_failed", _REPORT_STORAGE_FAILED_MESSAGE
        ) from exc

    with ExitStack() as stack:
        try:
            with _private_dir_fd(profile_root, create=create) as profile_fd:
                root_fd = stack.enter_context(
                    _private_dir_fd("bug-reports", dir_fd=profile_fd, create=create)
                )
            fcntl.flock(root_fd, fcntl.LOCK_EX)
            stack.callback(_unlock_quietly, root_fd)
        except FileNotFoundError as exc:
            if not create:
                raise ReportError(
                    "report_not_found", _REPORT_NOT_FOUND_MESSAGE
                ) from exc
            raise ReportError(
                "report_storage_failed", _REPORT_STORAGE_FAILED_MESSAGE
            ) from exc
        except OSError as exc:
            raise ReportError(
                "report_storage_failed", _REPORT_STORAGE_FAILED_MESSAGE
            ) from exc
        yield root_fd, profile_root / "bug-reports"


def create_report(payload: object) -> ReportReceipt:
    """Validate and atomically create a new local bug report under bug-reports/YYYY-MM/."""
    report = validate_create_report(payload)
    with _locked_reports_root(create=True) as (root_fd, reports_root):
        try:
            created_at = _utc_now()
            month_name = _month_dir_name(created_at)
            with _private_dir_fd(month_name, dir_fd=root_fd, create=True) as month_fd:
                for _ in range(_MAX_ID_ATTEMPTS):
                    report_id = format_report_id(created_at, short_id=_next_short_id())
                    filename = f"{report_id}.md"
                    try:
                        os.lstat(filename, dir_fd=month_fd)
                        continue
                    except FileNotFoundError:
                        pass
                    content = render_report(report_id, report).encode("utf-8")
                    with _staged_temp_file(month_fd, content) as temp_name:
                        try:
                            os.link(
                                temp_name,
                                filename,
                                src_dir_fd=month_fd,
                                dst_dir_fd=month_fd,
                            )
                        except FileExistsError:
                            continue
                    _fsync_dir(month_fd)
                    return ReportReceipt(
                        report_id=report_id,
                        path=str(reports_root / month_name / filename),
                    )
        except OSError as exc:
            raise ReportError(
                "report_storage_failed", _REPORT_STORAGE_FAILED_MESSAGE
            ) from exc
        raise ReportError("report_storage_failed", _REPORT_STORAGE_FAILED_MESSAGE)


def add_report_update(payload: object) -> ReportReceipt:
    """Validate and atomically append a timestamped update to an existing local bug report."""
    update = validate_add_report_update(payload)
    created_at = parse_report_id(update.report_id)
    assert created_at is not None
    month_name = _month_dir_name(created_at)
    filename = f"{update.report_id}.md"

    with (
        _locked_reports_root(create=False) as (root_fd, reports_root),
        ExitStack() as stack,
    ):
        try:
            try:
                month_fd = stack.enter_context(
                    _private_dir_fd(month_name, dir_fd=root_fd, create=False)
                )
                with _private_report_fd(filename, dir_fd=month_fd) as report_fd:
                    existing = _read_all(report_fd)
            except FileNotFoundError as exc:
                raise ReportError(
                    "report_not_found", _REPORT_NOT_FOUND_MESSAGE
                ) from exc

            updated_at = _utc_now()
            chunk = render_report_update(update, updated_at).encode("utf-8")
            separator = b"\n" if existing and not existing.endswith(b"\n") else b""
            with _staged_temp_file(month_fd, existing + separator + chunk) as temp_name:
                os.replace(
                    temp_name,
                    filename,
                    src_dir_fd=month_fd,
                    dst_dir_fd=month_fd,
                )
            _fsync_dir(month_fd)
            return ReportReceipt(
                report_id=update.report_id,
                path=str(reports_root / month_name / filename),
            )
        except ReportError:
            raise
        except OSError as exc:
            raise ReportError(
                "report_storage_failed", _REPORT_STORAGE_FAILED_MESSAGE
            ) from exc
