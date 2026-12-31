import json
import tomllib
from . import later
from typing import Any
from ..doctor import (
    ModeEvidence,
    NormalizedUsage,
    check_scope,
    finalize_usage,
)

HOSTS = {
    "0.179.0": ["auth.openai.com", "chatgpt.com"],
    "0.180.0": ["auth.openai.com", "chatgpt.com"],
}
DRY_FLAGS = []


def permissions(template):
    config = tomllib.loads(template["config.toml"])
    return {k: config[k] for k in ("sandbox_mode", "approval_policy", "web_search")}


def valid_refresh(old, new):
    before, after = old["tokens"], new["tokens"]
    return (
        before.keys() == after.keys()
        and old["auth_mode"] == new["auth_mode"] == "chatgpt"
        and old["OPENAI_API_KEY"] is None
        and new["OPENAI_API_KEY"] is None
        and before["account_id"] == after["account_id"]
        and all(
            isinstance(after[k], str) and after[k].strip()
            for k in ("id_token", "access_token", "refresh_token", "account_id")
        )
        and later(old["last_refresh"], new["last_refresh"])
    )


DRY_WORKTREE = False
NATIVE_FORMAT = "jsonl"


def native_argv(model: str | None, effort=None) -> list[str]:
    args = ["codex", "exec", "--skip-git-repo-check", "--json"]
    if model:
        args.extend(["--model", model])
    if effort is not None:
        args.extend(
            ["-c", "model_reasoning_effort=" + json.dumps(effort, ensure_ascii=False)]
        )
    return [*args, "-"]


def check_mode(m: ModeEvidence) -> list[str]:
    reasons: list[str] = []
    sandbox = m.extras.get("sandbox")
    if not sandbox:
        reasons.append("sandbox_unknown")
    elif sandbox != "danger-full-access":
        reasons.append("sandbox_unexpected")
    if m.extras.get("project_config_loaded") is not False:
        reasons.append("project_config_loaded")
    if m.extras.get("web_search") != "disabled":
        reasons.append("web_search_enabled")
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
