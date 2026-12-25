from typing import Any
from ..doctor import (
    ModeEvidence,
    NormalizedUsage,
    check_scope,
    finalize_usage,
)

DRY_WORKTREE = True
NATIVE_FORMAT = "json"


def native_argv(model: str | None) -> list[str]:
    args = ["claude", "-p", "--output-format", "json"]
    if model:
        args.extend(["--model", model])
    return args


def check_mode(m: ModeEvidence) -> list[str]:
    reasons: list[str] = []
    if m.auth_kind != "subscription":
        reasons.append("invalid_auth_kind")
    if m.extras.get("token_in_docker_config", False):
        reasons.append("token_in_docker_config")
    if m.mode == "dry":
        if m.extras.get("external_oauth_visible", True):
            reasons.append("external_oauth_leaked")
        if not m.extras.get("linux_os_dedicated_login", False):
            reasons.append("missing_dedicated_os_login")
    return reasons


def normalize_usage(
    raw: dict[str, Any] | None,
    *,
    scope: str = "round",
    fresh_single_turn: bool = False,
    version: str = "",
) -> NormalizedUsage:
    if bad := check_scope(scope, fresh_single_turn, version):
        return bad
    if not raw:
        return finalize_usage(
            None, None, None, source=scope, precision="exact", version=version
        )
    inp, cc, cr, out = (
        raw.get("input_tokens"),
        raw.get("cache_creation_input_tokens"),
        raw.get("cache_read_input_tokens"),
        raw.get("output_tokens"),
    )
    total = (
        None
        if type(inp) is not int or type(cc) is not int or type(cr) is not int
        else inp + cc + cr
    )
    return finalize_usage(
        total,
        cr,
        out,
        source=scope,
        precision="exact",
        version=version,
        raw_parts=(inp, cc, cr),
    )
