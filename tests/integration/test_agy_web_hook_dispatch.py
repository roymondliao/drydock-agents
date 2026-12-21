"""Integration tests for TASK-003 agy Web hook dispatch preflight and per-round env overrides."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest
from tasks_stdio import mcp_stdio
from test_worker_profiles import binding, mcp_round, run_cli
from test_worker_profiles import profile_workers as profile_workers

from drydock_agents.adapters.agy.hooks import (
    hooks_path,
    install_web_hook,
    load_packaged_web_hook,
)


@pytest.mark.asyncio
async def test_agy_start_and_resume_override_parent_web_env_across_cli_and_mcp(
    fixture_entry, fixture_env, profile_workers, monkeypatch
):
    monkeypatch.setenv("FIXTURE_AGY_VERSION", "1.6.1")
    agy_profile = (profile_workers / "agy").resolve()
    target = install_web_hook(agy_profile)
    lock_file = agy_profile / ".drydock-hooks.lock"
    if lock_file.exists():
        lock_file.unlink()
    before = (target.read_bytes(), target.lstat().st_ino, target.lstat().st_mtime_ns)

    monkeypatch.setenv("FIXTURE_RECORD_ENV", "1")
    monkeypatch.setenv("DRY_WORKER_WEB", "1")

    # 1. Parent env has DRY_WORKER_WEB=1, CLI start omits --web -> worker sees "0".
    code, first = run_cli(
        fixture_entry, fixture_env, "start", backend="agy", task="dry start"
    )
    assert code == 0, first
    workspace = Path(first["workspace"])
    assert json.loads((workspace / "worker-env.json").read_text()) == {
        "DRY_WORKER_WEB": "0"
    }
    assert first["request"]["permissions"]["web"] is False
    assert first["request"]["permissions"]["web_url_access"] == "deny"
    assert first["request"]["permissions"]["web_search"] == "deny_by_hook"
    assert first["request"]["permissions"]["context_filter"] == "partial"
    assert first["warnings"] == []

    # 2. Parent env has DRY_WORKER_WEB=0, CLI resume sets --web -> worker sees "1".
    monkeypatch.setenv("DRY_WORKER_WEB", "0")
    code, second = run_cli(
        fixture_entry,
        fixture_env,
        "resume",
        **binding(first),
        task="web resume cli",
        web=True,
    )
    assert code == 0, second
    assert binding(second) == binding(first)
    assert json.loads((workspace / "worker-env.json").read_text()) == {
        "DRY_WORKER_WEB": "1"
    }
    assert second["request"]["permissions"]["web"] is True
    assert second["request"]["permissions"]["web_url_access"] == "native"
    assert second["request"]["permissions"]["web_search"] == "native"
    assert second["request"]["permissions"]["context_filter"] == "partial"
    assert second["warnings"] == []

    # 3. MCP server with DRY_WORKER_WEB=1 overrides omitted/false resume to "0".
    async with mcp_stdio(
        fixture_entry, fixture_env, env=os.environ | {"DRY_WORKER_WEB": "1"}
    ) as mcp:
        third = await mcp_round(mcp, "resume", **binding(first), task="dry resume mcp")
    assert third["status"] == "completed", third
    assert binding(third) == binding(first)
    assert json.loads((workspace / "worker-env.json").read_text()) == {
        "DRY_WORKER_WEB": "0"
    }
    assert third["request"]["permissions"]["web"] is False
    assert third["request"]["permissions"]["web_search"] == "deny_by_hook"
    assert third["warnings"] == []

    # 4. MCP server with DRY_WORKER_WEB=0 overrides web=True resume to "1".
    async with mcp_stdio(
        fixture_entry, fixture_env, env=os.environ | {"DRY_WORKER_WEB": "0"}
    ) as mcp:
        fourth = await mcp_round(
            mcp, "resume", **binding(first), task="web resume mcp", web=True
        )
    assert fourth["status"] == "completed", fourth
    assert binding(fourth) == binding(first)
    assert json.loads((workspace / "worker-env.json").read_text()) == {
        "DRY_WORKER_WEB": "1"
    }
    assert fourth["request"]["permissions"]["web"] is True
    assert fourth["request"]["permissions"]["web_search"] == "native"
    assert fourth["warnings"] == []

    # Dispatch never modifies hooks.json or creates the init write lock.
    assert (
        target.read_bytes(),
        target.lstat().st_ino,
        target.lstat().st_mtime_ns,
    ) == before
    assert not lock_file.exists()


@pytest.mark.asyncio
async def test_agy_preflight_blocks_before_prompt_and_web_true_falls_back(
    fixture_entry, fixture_env, profile_workers, monkeypatch
):
    agy_profile = (profile_workers / "agy").resolve()
    trace = fixture_env / "trace"
    monkeypatch.setenv("FIXTURE_RECORD_ENV", "1")

    # 1. Old profile missing hooks.json -> fails before /permissions or task delivery.
    code, missing = run_cli(
        fixture_entry, fixture_env, "start", backend="agy", task="blocked missing"
    )
    assert code == 1 and missing["error"]["code"] == "configuration_invalid", missing
    assert "dry-worker init" in missing["error"]["remedy"]
    assert not trace.exists()
    assert not (agy_profile / ".gemini").exists()

    # 2. Disabled managed hook -> fails with conflict guidance before /permissions or prompt.
    group_name, group = load_packaged_web_hook()
    target = hooks_path(agy_profile)
    target.parent.mkdir(mode=0o700, parents=True)
    disabled_raw = json.dumps({group_name: {**group, "enabled": False}}).encode("utf-8")
    target.write_bytes(disabled_raw)
    before = (
        target.read_bytes(),
        target.lstat().st_ino,
        target.lstat().st_mtime_ns,
    )
    code, disabled = run_cli(
        fixture_entry, fixture_env, "start", backend="agy", task="blocked disabled"
    )
    assert code == 1 and disabled["error"]["code"] == "configuration_invalid", disabled
    assert "disabled" in disabled["error"]["message"].lower()
    assert "conflict" in disabled["error"]["remedy"].lower()
    assert not trace.exists()
    assert (
        target.read_bytes(),
        target.lstat().st_ino,
        target.lstat().st_mtime_ns,
    ) == before
    shutil.rmtree(agy_profile / ".gemini")

    # 3. Unverified platform (freebsd) even with 1.5.28 and installed hook -> fails before /permissions.
    install_web_hook(agy_profile)
    monkeypatch.setenv("FIXTURE_AGY_WEB_HOOK_PLATFORM", "freebsd")
    code, bad_plat = run_cli(
        fixture_entry, fixture_env, "start", backend="agy", task="blocked platform"
    )
    assert code == 1 and bad_plat["error"]["code"] == "configuration_invalid", bad_plat
    assert "freebsd" in bad_plat["error"]["message"]
    assert "1.5.28" in bad_plat["error"]["message"]
    assert "1.5.x, 1.6.x" in bad_plat["error"]["remedy"]
    assert "dry-worker init" not in bad_plat["error"]["remedy"]
    assert not trace.exists()
    shutil.rmtree(agy_profile / ".gemini")
    monkeypatch.delenv("FIXTURE_AGY_WEB_HOOK_PLATFORM")

    # 4. Unverified agy version -> fails with version diagnostic before /permissions.
    monkeypatch.setenv("FIXTURE_AGY_VERSION", "1.7.0")
    code, bad_ver = run_cli(
        fixture_entry, fixture_env, "start", backend="agy", task="blocked version"
    )
    assert code == 1 and bad_ver["error"]["code"] == "configuration_invalid", bad_ver
    assert "1.7.0" in bad_ver["error"]["message"]
    assert "1.5.x, 1.6.x" in bad_ver["error"]["message"]
    assert "1.5.x, 1.6.x" in bad_ver["error"]["remedy"]
    assert "dry-worker init" not in bad_ver["error"]["remedy"]
    assert "web=true" not in bad_ver["error"]["remedy"]
    assert not trace.exists()
    assert not (agy_profile / ".gemini").exists()

    # 4. Explicit web=true succeeds on the same old profile (no hook) and unverified version.
    code, started = run_cli(
        fixture_entry,
        fixture_env,
        "start",
        backend="agy",
        task="native web start",
        web=True,
    )
    assert code == 0, started
    workspace = Path(started["workspace"])
    assert json.loads((workspace / "worker-env.json").read_text()) == {
        "DRY_WORKER_WEB": "1"
    }
    assert started["request"]["permissions"]["web"] is True
    assert started["request"]["permissions"]["web_url_access"] == "native"
    assert started["request"]["permissions"]["web_search"] == "native"
    assert started["warnings"] == []

    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        resumed = await mcp_round(
            mcp,
            "resume",
            **binding(started),
            task="native web resume",
            web=True,
        )
    assert resumed["status"] == "completed", resumed
    assert binding(resumed) == binding(started)
    assert json.loads((workspace / "worker-env.json").read_text()) == {
        "DRY_WORKER_WEB": "1"
    }
    assert resumed["request"]["permissions"]["web_search"] == "native"
    assert not (agy_profile / ".gemini").exists()
