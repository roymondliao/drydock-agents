from typing import Any
from ..doctor import (
    ModeEvidence,
    NormalizedUsage,
    check_scope,
    finalize_usage,
    minor_of,
)

ALLOWED_MINORS = frozenset({"0.172", "0.174"})


def check_mode(m: ModeEvidence) -> list[str]:
    reasons: list[str] = []
    if minor_of(m.cli_version) not in ALLOWED_MINORS:
        reasons.append("unsupported_version")
    if m.auth_kind != "chatgpt_subscription":
        reasons.append("invalid_auth_kind")
    if not m.extras.get("readonly_auth_source", False):
        reasons.append("auth_source_not_readonly")
    if not m.extras.get("private_tmpfs_refresh", False):
        reasons.append("missing_private_tmpfs_refresh")
    if m.extras.get("writable_layer_refresh", False):
        reasons.append("writable_layer_refresh_blocked")
    return reasons


def normalize_usage(
    raw: dict[str, Any] | None,
    *,
    scope: str = "session",
    fresh_single_turn: bool = False,
    version: str = "",
) -> NormalizedUsage:
    if bad := check_scope(scope, fresh_single_turn, version):
        return bad
    if not raw:
        return finalize_usage(
            None, None, None, source=scope, precision="exact", version=version
        )
    return finalize_usage(
        raw.get("input_tokens"),
        raw.get("cached_input_tokens"),
        raw.get("output_tokens"),
        source=scope,
        precision="exact",
        version=version,
    )
