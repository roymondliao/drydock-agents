"""Core schemas, clock abstractions, backend interface, usage normalization, and redaction."""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

SCHEMA_VERSION = 1
RUN_KINDS = frozenset({"fixture", "sandbox", "live"})
MODES = frozenset({"native", "dry"})
HARNESSES = frozenset({"claude", "codex", "agy"})
QUALIFYING_OUTCOMES = frozenset(
    {"passed", "failed_verification", "failed_execution", "timeout"}
)
NON_QUALIFYING_OUTCOMES = frozenset(
    {"infra_error", "rate_limited", "unknown", "cancelled"}
)
ALL_OUTCOMES = QUALIFYING_OUTCOMES | NON_QUALIFYING_OUTCOMES

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}"),
    re.compile(r"sk-[A-Za-z0-9_-]{12,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{12,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"FAKE_SECRET_[A-Za-z0-9_-]+"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._-]{8,}"),
    re.compile(
        r"(?i)((?:api[_-]?key|token|secret|password)\s*[=:]\s*['\"]?)[^\s'\",;}{]{6,}"
    ),
)


def redact_secrets(text: str) -> str:
    """Replace credential-like tokens with a fixed placeholder."""
    redacted = text
    for pattern in _SECRET_PATTERNS:
        if pattern.groups:
            redacted = pattern.sub(r"\1[REDACTED]", redacted)
        else:
            redacted = pattern.sub("[REDACTED]", redacted)
    return redacted


def sanitize_value(value: Any) -> Any:
    """Recursively redact secret patterns from JSON-serializable values."""
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, list):
        return [sanitize_value(item) for item in value]
    if isinstance(value, dict):
        return {str(k): sanitize_value(v) for k, v in value.items()}
    return value


def compute_fingerprint(payload: dict[str, Any]) -> str:
    """Compute a stable SHA-256 fingerprint over sorted-key compact UTF-8 JSON."""
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class Clock(Protocol):
    """Monotonic and UTC clock interface."""

    def monotonic_ns(self) -> int: ...

    def utc_now(self) -> datetime: ...


class SystemClock:
    """Live system clock."""

    def monotonic_ns(self) -> int:
        return time.monotonic_ns()

    def utc_now(self) -> datetime:
        return datetime.now(UTC)


class FakeClock:
    """Deterministic clock for offline tests and fixture runs."""

    def __init__(
        self,
        *,
        start_utc: datetime | None = None,
        start_ns: int = 0,
        auto_step_ns: int = 0,
    ) -> None:
        self._utc = start_utc or datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)
        self._ns = start_ns
        self._auto_step_ns = auto_step_ns

    def advance(self, delta_ns: int) -> None:
        self._ns += delta_ns
        self._utc += timedelta(microseconds=delta_ns / 1000)

    def monotonic_ns(self) -> int:
        current = self._ns
        if self._auto_step_ns:
            self.advance(self._auto_step_ns)
        return current

    def utc_now(self) -> datetime:
        return self._utc


def _valid_non_neg_int(value: Any) -> tuple[int | None, str | None]:
    if value is None:
        return None, "missing_field"
    if isinstance(value, bool) or not isinstance(value, int):
        return None, "invalid_type"
    if value < 0:
        return None, "invalid_negative"
    return value, None


@dataclass(frozen=True)
class Usage:
    """Normalized token usage for a single trial."""

    input: int | None
    cached: int | None
    output: int | None
    scope: str | None
    precision: str
    source: str
    missing_reason: str | None = None

    cache_creation: int | None = None
    plain_input: int | None = None

    def uncached(self) -> int | None:
        if (
            self.input is None
            or self.cached is None
            or self.input < 0
            or self.cached < 0
            or self.cached > self.input
        ):
            return None
        return self.input - self.cached

    def total(self) -> int | None:
        if (
            self.input is None
            or self.output is None
            or self.input < 0
            or self.output < 0
        ):
            return None
        return self.input + self.output

    def to_dict(self) -> dict[str, Any]:
        return {
            "input": self.input,
            "cached": self.cached,
            "cache_creation": self.cache_creation,
            "plain_input": self.plain_input,
            "output": self.output,
            "scope": self.scope,
            "precision": self.precision,
            "source": self.source,
            "missing_reason": (
                redact_secrets(self.missing_reason)
                if self.missing_reason is not None
                else None
            ),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Usage:
        return normalize_usage(
            input_tokens=data.get("input"),
            cached_tokens=data.get("cached"),
            cache_creation=data.get("cache_creation"),
            plain_input=data.get("plain_input"),
            output_tokens=data.get("output"),
            scope=data.get("scope"),
            precision=str(data.get("precision", "unknown")),
            source=str(data.get("source", "unknown")),
            missing_reason=data.get("missing_reason"),
        )


def normalize_usage(
    *,
    input_tokens: Any,
    cached_tokens: Any,
    cache_creation=None,
    plain_input=None,
    output_tokens: Any,
    scope: str | None,
    precision: str,
    source: str,
    missing_reason: str | None = None,
) -> Usage:
    """Validate token counts, excluding only invalid metrics and their derivatives."""
    reasons: list[str] = []
    if missing_reason:
        reasons.append(missing_reason)

    in_val, in_err = _valid_non_neg_int(input_tokens)
    if in_err and not missing_reason:
        reasons.append(f"input:{in_err}")

    cached_val, cached_err = _valid_non_neg_int(cached_tokens)
    if cached_err and not missing_reason:
        reasons.append(f"cached:{cached_err}")

    out_val, out_err = _valid_non_neg_int(output_tokens)
    if out_err and not missing_reason:
        reasons.append(f"output:{out_err}")

    if in_val is not None and cached_val is not None and cached_val > in_val:
        cached_val = None
        reasons.append("cached_exceeds_input")

    combined_reason = ";".join(dict.fromkeys(reasons)) if reasons else None
    return Usage(
        input=in_val,
        cached=cached_val,
        cache_creation=cache_creation,
        plain_input=plain_input,
        output=out_val,
        scope=scope,
        precision=precision,
        source=source,
        missing_reason=combined_reason,
    )


@dataclass(frozen=True)
class TrialSpec:
    """Specification for a single Native or Dry trial."""

    campaign: str
    pair_id: str
    suite: str
    task_id: str
    ordinal: int
    harness: str
    mode: str
    attempt: int = 1
    run_kind: str = "fixture"
    model: str = "fixture-model"
    effort: str | None = None
    timeout_s: float = 60.0
    slots: int = 2

    def to_dict(self) -> dict[str, Any]:
        return {
            "campaign": self.campaign,
            "pair_id": self.pair_id,
            "suite": self.suite,
            "task_id": self.task_id,
            "ordinal": self.ordinal,
            "harness": self.harness,
            "mode": self.mode,
            "attempt": self.attempt,
            "run_kind": self.run_kind,
            "model": self.model,
            "effort": self.effort,
            "timeout_s": self.timeout_s,
            "slots": self.slots,
        }


@dataclass(frozen=True)
class TrialResult:
    """Persisted result record for a single trial."""

    campaign: str
    pair_id: str
    suite: str
    task_id: str
    ordinal: int
    harness: str
    mode: str
    attempt: int
    run_kind: str
    fingerprint: str
    order: int
    started_at: str
    ended_at: str
    elapsed_ns: int | None
    image_digest: str
    container_id: str
    model: str
    effort: str | None
    versions: dict[str, str]
    configured: dict[str, Any]
    observed: dict[str, Any]
    outcome: str
    stage: str
    reason_code: str | None
    exit_code: int | None
    reward: float | None
    verified: bool
    cleaned: bool
    usage: Usage
    queue_ns: int = 0
    overlaps: list[str] = field(default_factory=list)
    cleanup_reason: str | None = None
    schema_version: int = SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "campaign": self.campaign,
            "pair_id": self.pair_id,
            "suite": self.suite,
            "task_id": self.task_id,
            "ordinal": self.ordinal,
            "harness": self.harness,
            "mode": self.mode,
            "attempt": self.attempt,
            "run_kind": self.run_kind,
            "fingerprint": self.fingerprint,
            "order": self.order,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "elapsed_ns": self.elapsed_ns,
            "queue_ns": self.queue_ns,
            "overlaps": list(self.overlaps),
            "image_digest": self.image_digest,
            "container_id": self.container_id,
            "model": self.model,
            "effort": self.effort,
            "versions": sanitize_value(self.versions),
            "configured": sanitize_value(self.configured),
            "observed": sanitize_value(self.observed),
            "outcome": self.outcome,
            "stage": self.stage,
            "reason_code": (
                redact_secrets(self.reason_code)
                if self.reason_code is not None
                else None
            ),
            "exit_code": self.exit_code,
            "reward": self.reward,
            "verified": self.verified,
            "cleaned": self.cleaned,
            "cleanup_reason": (
                redact_secrets(self.cleanup_reason)
                if self.cleanup_reason is not None
                else None
            ),
            "usage": self.usage.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TrialResult:
        version = data.get("schema_version")
        if version != SCHEMA_VERSION:
            raise ValueError(f"Unsupported schema_version: {version!r}")
        outcome = str(data["outcome"])
        if outcome not in ALL_OUTCOMES:
            raise ValueError(f"Unknown outcome: {outcome!r}")
        run_kind = str(data["run_kind"])
        if run_kind not in RUN_KINDS:
            raise ValueError(f"Unknown run_kind: {run_kind!r}")
        mode = str(data["mode"])
        if mode not in MODES:
            raise ValueError(f"Unknown mode: {mode!r}")
        if type(data["verified"]) is not bool or type(data["cleaned"]) is not bool:
            raise ValueError("Invalid verification or cleanup flag")
        if (outcome == "passed") != data["verified"]:
            raise ValueError("Conflicting verdict")
        usage_raw = data.get("usage")
        if not isinstance(usage_raw, dict):
            raise ValueError("Missing usage object")
        elapsed_raw = data.get("elapsed_ns")
        if elapsed_raw is not None and (
            isinstance(elapsed_raw, bool) or not isinstance(elapsed_raw, int)
        ):
            raise ValueError("elapsed_ns must be int or None")
        return cls(
            schema_version=SCHEMA_VERSION,
            campaign=str(data["campaign"]),
            pair_id=str(data["pair_id"]),
            suite=str(data["suite"]),
            task_id=str(data["task_id"]),
            ordinal=int(data["ordinal"]),
            harness=str(data["harness"]),
            mode=mode,
            attempt=int(data["attempt"]),
            run_kind=run_kind,
            fingerprint=str(data["fingerprint"]),
            order=int(data["order"]),
            started_at=str(data["started_at"]),
            ended_at=str(data["ended_at"]),
            elapsed_ns=elapsed_raw,
            queue_ns=int(data.get("queue_ns", 0)),
            overlaps=[str(x) for x in data.get("overlaps", [])],
            image_digest=str(data["image_digest"]),
            container_id=str(data["container_id"]),
            model=str(data["model"]),
            effort=data.get("effort"),
            versions={
                str(k): str(v) for k, v in dict(data.get("versions", {})).items()
            },
            configured=dict(data.get("configured", {})),
            observed=dict(data.get("observed", {})),
            outcome=outcome,
            stage=str(data["stage"]),
            reason_code=data.get("reason_code"),
            exit_code=data.get("exit_code"),
            reward=data.get("reward"),
            verified=bool(data["verified"]),
            cleaned=bool(data["cleaned"]),
            cleanup_reason=data.get("cleanup_reason"),
            usage=Usage.from_dict(usage_raw),
        )


@dataclass(frozen=True)
class ProbeResult:
    """Non-sensitive result of a backend capability probe."""

    ok: bool
    cli_version: str | None
    reason: str | None = None


class Backend(Protocol):
    """Contract shared by fixture and future live harness backends."""

    @property
    def name(self) -> str: ...

    def probe(self, *, cli_version: str | None = None) -> ProbeResult: ...

    def native_argv(self, spec: TrialSpec) -> list[str]: ...

    def dry_options(self, spec: TrialSpec) -> list[str]: ...

    def parse_usage(self, raw: dict[str, Any], *, mode: str) -> Usage: ...


@dataclass(frozen=True)
class FixtureBackend:
    """Offline fixture backend reusable by downstream tests."""

    name: str = "claude"
    version: str = "2.1.348 (fixture)"

    def probe(self, *, cli_version: str | None = None) -> ProbeResult:
        return ProbeResult(ok=True, cli_version=cli_version or self.version)

    def native_argv(self, spec: TrialSpec) -> list[str]:
        argv = [self.name, "-p", "--output-format", "json"]
        if spec.model:
            argv.extend(["--model", spec.model])
        return argv

    def dry_options(self, spec: TrialSpec) -> list[str]:
        return ["--model", spec.model] if spec.model else []

    def parse_usage(self, raw: dict[str, Any], *, mode: str) -> Usage:
        if mode == "dry":
            metadata = raw.get("metadata")
            usage_map = metadata.get("usage") if isinstance(metadata, dict) else None
            if not isinstance(usage_map, dict):
                return Usage(
                    input=None,
                    cached=None,
                    output=None,
                    scope=None,
                    precision="unknown",
                    source="drydock_json",
                    missing_reason="missing_usage",
                )
            scope = "round" if usage_map.get("round") is not None else "session"
            tokens = usage_map.get(scope)
            if not isinstance(tokens, dict):
                return Usage(
                    input=None,
                    cached=None,
                    output=None,
                    scope=None,
                    precision="unknown",
                    source="drydock_json",
                    missing_reason="missing_usage",
                )
            return normalize_usage(
                input_tokens=tokens.get("input_tokens"),
                cached_tokens=tokens.get("cached_input_tokens"),
                output_tokens=tokens.get("output_tokens"),
                scope=scope,
                precision="exact",
                source="drydock_json",
            )

        if mode == "native":
            tokens = raw.get("usage")
            if not isinstance(tokens, dict):
                return Usage(
                    input=None,
                    cached=None,
                    output=None,
                    scope=None,
                    precision="unknown",
                    source="claude_json",
                    missing_reason="missing_usage",
                )
            base_in = tokens.get("input_tokens")
            cache_create = tokens.get("cache_creation_input_tokens")
            cache_read = tokens.get("cache_read_input_tokens")
            total_in: Any
            if (
                base_in is None
                or isinstance(base_in, bool)
                or not isinstance(base_in, int)
                or isinstance(cache_create, bool)
                or not isinstance(cache_create, int)
                or isinstance(cache_read, bool)
                or not isinstance(cache_read, int)
            ):
                total_in = None if base_in is None else "invalid"
            elif base_in < 0 or cache_create < 0 or cache_read < 0:
                total_in = -1
            else:
                total_in = base_in + cache_create + cache_read
            return normalize_usage(
                input_tokens=total_in,
                cached_tokens=cache_read,
                output_tokens=tokens.get("output_tokens"),
                scope="round",
                precision="exact",
                source="claude_json",
            )

        raise ValueError(f"Unsupported mode: {mode!r}")


def sample_trial_result(
    *,
    campaign: str = "demo",
    pair_id: str = "fixture-smoke-001-claude",
    suite: str = "fixture",
    task_id: str = "smoke-001",
    ordinal: int = 1,
    harness: str = "claude",
    mode: str = "native",
    attempt: int = 1,
    run_kind: str = "fixture",
    fingerprint: str = "fixture-fp-001",
    order: int = 1,
    elapsed_ns: int | None = 1_000_000_000,
    outcome: str = "passed",
    verified: bool = True,
    reward: float | None = 1.0,
    cleaned: bool = True,
    usage: Usage | None = None,
    reason_code: str | None = None,
    observed: dict[str, Any] | None = None,
) -> TrialResult:
    """Build a valid TrialResult sample for downstream unit tests."""
    return TrialResult(
        campaign=campaign,
        pair_id=pair_id,
        suite=suite,
        task_id=task_id,
        ordinal=ordinal,
        harness=harness,
        mode=mode,
        attempt=attempt,
        run_kind=run_kind,
        fingerprint=fingerprint,
        order=order,
        started_at="2026-01-01T00:00:00+00:00",
        ended_at="2026-01-01T00:00:01+00:00",
        elapsed_ns=elapsed_ns,
        image_digest="fixture:local",
        container_id=f"fixture-{mode}-{attempt}",
        model="fixture-model",
        effort=None,
        versions={"cli": "2.1.348 (fixture)", "eval": "task-001"},
        configured={"mode": mode, "model": "fixture-model"},
        observed=observed or {"mode": mode, "model": "fixture-model"},
        outcome=outcome,
        stage="verify" if verified else "execute",
        reason_code=reason_code,
        exit_code=0 if outcome == "passed" else 1,
        reward=reward,
        verified=verified,
        cleaned=cleaned,
        usage=usage
        or Usage(
            input=16,
            cached=3,
            output=7,
            scope="round",
            precision="exact",
            source="claude_json" if mode == "native" else "drydock_json",
        ),
    )
