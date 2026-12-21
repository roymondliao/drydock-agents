from dataclasses import dataclass, field
from importlib import import_module
from types import ModuleType
from typing import Any

BACKENDS = {
    "claude": "backends.claude",
    "codex": "backends.codex",
    "agy": "backends.agy",
}
PARITY_FIELDS = ("cli_version", "model", "effort", "permissions", "config_digest")


@dataclass(frozen=True)
class ModeEvidence:
    mode: str
    cli_version: str = ""
    auth_kind: str = ""
    paid_fallback_blocked: bool = False
    isolation_verified: bool = False
    initial_login_ok: bool = False
    refresh_ok: bool = False
    restart_ok: bool = False
    model: str = ""
    effort: str = ""
    permissions: str = ""
    config_digest: str = ""
    extras: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PairEvidence:
    native: ModeEvidence
    dry: ModeEvidence


@dataclass(frozen=True)
class DoctorReport:
    harness: str
    allowed: bool
    reasons: tuple[str, ...]
    modes: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass(frozen=True)
class NormalizedUsage:
    input_tokens: int | None
    cached_input_tokens: int | None
    output_tokens: int | None
    source: str
    precision: str
    version: str
    status: str
    notes: tuple[str, ...] = ()


def minor_of(version: str) -> str | None:
    parts = version.strip().split(".")
    return (
        f"{parts[0]}.{parts[1]}"
        if len(parts) in (2, 3) and all(p.isdigit() for p in parts)
        else None
    )


def load_backend(name: str) -> ModuleType:
    if name not in BACKENDS:
        raise ValueError(f"unsupported:{name}")
    prefix = f"{__package__}." if __package__ else ""
    return import_module(f"{prefix}{BACKENDS[name]}")


def finalize_usage(
    inp: int | None,
    cached: int | None,
    out: int | None,
    *,
    source: str,
    precision: str,
    version: str,
    notes: tuple[str, ...] = (),
    raw_parts: tuple[int | None, ...] = (),
) -> NormalizedUsage:
    def valid(value):
        return type(value) is int and value >= 0

    anomaly = any(
        v is not None and not valid(v) for v in (inp, cached, out, *raw_parts)
    )
    if not valid(inp) or any(not valid(v) for v in raw_parts):
        inp = None
    if not valid(out):
        out = None
    if not valid(cached):
        cached = None
    if inp is not None and cached is not None and cached > inp:
        cached = None
        anomaly = True
    status = "anomaly" if anomaly else "missing" if None in (inp, cached, out) else "ok"
    return NormalizedUsage(inp, cached, out, source, precision, version, status, notes)


def check_scope(
    scope: str, fresh_single_turn: bool, version: str
) -> NormalizedUsage | None:
    if scope == "round" or (scope == "session" and fresh_single_turn):
        return None
    note = "unverified_session_scope" if scope == "session" else "unknown_usage_scope"
    return NormalizedUsage(
        None, None, None, "unknown", "unknown", version, "missing", (note,)
    )


def run_doctor(harness: str, evidence: PairEvidence | None = None) -> DoctorReport:
    if harness not in BACKENDS:
        return DoctorReport(harness, False, (f"unsupported:{harness}",))
    if evidence is None:
        return DoctorReport(
            harness, False, ("isolation_unverified", "missing_evidence")
        )
    backend, all_reasons, modes = load_backend(harness), [], {}
    for expected, m in (("native", evidence.native), ("dry", evidence.dry)):
        r = [
            *([] if m.mode == expected else ["mode_mismatch"]),
            *([] if m.isolation_verified else ["isolation_unverified"]),
            *(["api_key_blocked"] if m.auth_kind == "api_key" else []),
            *([] if m.paid_fallback_blocked else ["paid_fallback_unblocked"]),
            *([] if m.initial_login_ok else ["initial_login_failed"]),
            *([] if m.refresh_ok else ["refresh_failed"]),
            *([] if m.restart_ok else ["restart_failed"]),
            *backend.check_mode(m),
        ]
        modes[expected] = {
            "initial_login_ok": m.initial_login_ok,
            "refresh_ok": m.refresh_ok,
            "restart_ok": m.restart_ok,
            "reasons": tuple(r),
        }
        all_reasons.extend(f"{expected}:{item}" for item in r)
    for attr in PARITY_FIELDS:
        if not (nv := getattr(evidence.native, attr)) or nv != getattr(
            evidence.dry, attr
        ):
            all_reasons.append(f"parity_mismatch:{attr}")
    return DoctorReport(harness, not all_reasons, tuple(all_reasons), modes)
