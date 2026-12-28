import json
from . import later
from typing import Any
from ..doctor import ModeEvidence, NormalizedUsage, finalize_usage

HOSTS = {
    "1.6.3": [
        "oauth2.googleapis.com",
        "daily-cloudcode-pa.googleapis.com",
        "www.googleapis.com",
    ]
}
# agy drops this display-only field when it refreshes the token.
OPTIONAL_FIELDS = {"tier_display_name"}
DRY_FLAGS = ["--sandbox", "--settings permissions.allow", "--settings permissions.deny"]


def permissions(template):
    return json.loads(template[".gemini/antigravity-cli/settings.json"])[
        "toolPermission"
    ]


def valid_refresh(old, new):
    before, after = old["token"], new["token"]
    return (
        before.keys() == after.keys()
        and all(
            isinstance(new[k], str) and new[k].strip()
            for k in ("auth_method", "id_token_email")
        )
        and old["auth_method"] == new["auth_method"]
        and old["id_token_email"] == new["id_token_email"]
        and all(
            isinstance(after[k], str) and after[k].strip()
            for k in ("access_token", "refresh_token")
        )
        and later(before["expiry"], after["expiry"])
    )


DRY_WORKTREE = True
NATIVE_FORMAT = "jsonl"


def native_argv(model: str | None, effort=None) -> list[str]:
    args = ["agy", "--output-format", "stream-json"]
    if model:
        args.append("--model=" + model)
    if effort is not None:
        args.extend(["--effort", effort])
    return args


def check_mode(m: ModeEvidence) -> list[str]:
    reasons: list[str] = []
    if m.auth_kind != "subscription":
        reasons.append("invalid_auth_kind")
    if not m.extras.get("keyring_portable", False):
        reasons.append("keyring_not_portable")
    if not m.extras.get("readonly_external_store", False):
        reasons.append("external_store_not_readonly")
    if m.extras.get("image_baked_auth", False):
        reasons.append("auth_baked_into_image")
    if m.extras.get("source_writeback", False):
        reasons.append("auth_source_writeback")
    if not m.extras.get("web_hook_ok", False):
        reasons.append("web_hook_missing")
    return reasons


def normalize_usage(
    raw: dict[str, Any] | None,
    *,
    scope: str = "unknown",
    fresh_single_turn: bool = False,
    version: str = "",
) -> NormalizedUsage:
    notes = ["inferred_input_plus_cache_read", "thinking_tokens_attribution_unknown"]
    src = (
        scope
        if scope == "round" or (scope == "session" and fresh_single_turn)
        else "unknown"
    )
    if src == "unknown":
        return finalize_usage(
            None,
            None,
            None,
            source=src,
            precision="unknown",
            version=version,
            notes=(*notes, "session_scope_unknown"),
        )
    if not raw:
        return finalize_usage(
            None,
            None,
            None,
            source=src,
            precision="inferred",
            version=version,
            notes=tuple(notes),
        )
    # Drydock session counts already include cache reads.
    if "cached_input_tokens" in raw:
        return finalize_usage(
            raw.get("input_tokens"),
            raw.get("cached_input_tokens"),
            raw.get("output_tokens"),
            source=src,
            precision="inferred",
            version=version,
            notes=tuple(notes),
        )
    inp, cr, out = (
        raw.get("input_tokens"),
        raw.get("cache_read_tokens"),
        raw.get("output_tokens"),
    )
    total = None if type(inp) is not int or type(cr) is not int else inp + cr
    return finalize_usage(
        total,
        cr,
        out,
        source=src,
        precision="inferred",
        version=version,
        notes=tuple(notes),
        raw_parts=(inp, cr),
    )
