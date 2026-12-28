import json
from typing import Any
from ..doctor import (
    ModeEvidence,
    NormalizedUsage,
    check_scope,
    finalize_usage,
)

# From https://code.claude.com/docs/en/network-config (claude.ai account rows);
# confirm with the first authorized pair.
HOSTS = {"2.1.357": ["api.anthropic.com", "claude.ai", "platform.claude.com"]}
DRY_FLAGS = ["--allowedTools", "--add-dir"]


def permissions(template):
    return json.loads(template["settings.json"])["permissions"]


def valid_refresh(old, new):
    oauth = new["claudeAiOauth"]
    previous = old["claudeAiOauth"]["expiresAt"]
    if not isinstance(oauth, dict) or any(
        not isinstance(oauth.get(key), str) or not oauth[key].strip()
        for key in ("accessToken", "refreshToken")
    ):
        raise ValueError
    expiry = oauth["expiresAt"]
    if type(previous) is not int or type(expiry) is not int or expiry <= previous:
        raise ValueError
    return True


DRY_WORKTREE = True
NATIVE_FORMAT = "json"


def native_argv(model: str | None, effort: str | None = None) -> list[str]:
    args = ["claude", "-p", "--output-format", "json"]
    if model:
        args.extend(["--model", model])
    if effort is not None:
        args.extend(["--effort", effort])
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
    if "cached_input_tokens" in raw and "cache_creation_input_tokens" not in raw:
        # Drydock already includes both cache components in input_tokens.
        return finalize_usage(
            raw.get("input_tokens"),
            raw.get("cached_input_tokens"),
            raw.get("output_tokens"),
            source=scope,
            precision="exact",
            version=version,
            notes=("dry_cache_split_unavailable",),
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


def trial_usage(raw, mode):
    from ..measure import Usage

    raw = raw or {}
    normalized = normalize_usage(raw)
    reason = normalized.notes[0] if normalized.notes else None
    if normalized.status != "ok":
        reason = normalized.status
    total = normalized.input_tokens
    return Usage(
        total,
        normalized.cached_input_tokens,
        normalized.output_tokens,
        "round",
        "exact",
        "claude" if mode == "native" else "drydock",
        missing_reason=reason,
        plain_input=raw.get("input_tokens")
        if not normalized.notes and total is not None
        else None,
        cache_creation=raw.get("cache_creation_input_tokens")
        if total is not None
        else None,
    )
