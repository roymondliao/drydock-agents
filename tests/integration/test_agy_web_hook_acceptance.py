"""Acceptance tests for TASK-004 agy Web hook cross-entry, parallel, and native flows."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from dataclasses import replace
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest
from tasks_stdio import mcp_stdio
from test_browser_native_policy import NativeModel, run_native_fixture
from test_worker_profiles import (
    DOWN,
    ENTER,
    binding,
    mcp_round,
    run_cli,
    run_init,
)
from test_worker_profiles import profile_workers as profile_workers

from drydock_agents.adapters import BACKENDS
from drydock_agents.adapters.agy.adapter import AgyAdapter
from drydock_agents.adapters.agy.hooks import (
    hooks_path,
    install_web_hook,
    load_packaged_web_hook,
    require_web_hook_preflight,
    verify_web_hook,
)
from drydock_agents.core.discovery import Discovery
from drydock_agents.core.schemas import Status, TaskResult

CANDIDATE_WEB_TOOLS = frozenset(
    {
        "search_web",
        "read_url_content",
        "open_browser_url",
        "read_browser_page",
        "browser_subagent",
    }
)


def test_agy_old_profile_upgraded_via_init_skip_login_retries_successfully(
    fixture_entry, fixture_env, profile_workers, monkeypatch
):
    profile = (profile_workers / "agy").resolve()
    monkeypatch.setenv("FIXTURE_SETUP_NEEDED", "agy")

    code, blocked = run_cli(
        fixture_entry, fixture_env, "start", backend="agy", task="old profile"
    )
    assert code == 1 and blocked["error"]["code"] == "configuration_invalid", blocked
    assert str(hooks_path(profile)) in blocked["error"]["message"]
    assert "dry-worker init" in blocked["error"]["remedy"]

    code, output = run_init(
        fixture_entry,
        fixture_env,
        ("Select workers to enable", DOWN * 2 + b" " + ENTER),
        ("Native sign-in for agy", b"skip\n"),
    )
    assert code == 0, output
    assert verify_web_hook(profile).ok
    group_name, expected_group = load_packaged_web_hook()
    assert json.loads(hooks_path(profile).read_bytes()) == {group_name: expected_group}

    monkeypatch.delenv("FIXTURE_SETUP_NEEDED")
    code, retried = run_cli(
        fixture_entry, fixture_env, "start", backend="agy", task="retry"
    )
    assert code == 0, retried
    assert retried["request"]["permissions"]["web_search"] == "deny_by_hook"
    assert retried["request"]["permissions"]["web_url_access"] == "deny"
    assert retried["warnings"] == []


@pytest.mark.asyncio
async def test_agy_mcp_start_explicit_false_cli_resume_and_parallel_shared_profile(
    fixture_entry, fixture_env, profile_workers, monkeypatch
):
    profile = (profile_workers / "agy").resolve()
    target = install_web_hook(profile)
    lock_file = profile / ".drydock-hooks.lock"
    if lock_file.exists():
        lock_file.unlink()
    before = (target.read_bytes(), target.lstat().st_ino, target.lstat().st_mtime_ns)

    monkeypatch.setenv("FIXTURE_RECORD_ENV", "1")

    # 1. MCP start with explicit web=False under DRY_WORKER_WEB=1, then CLI resume --web and dry.
    async with mcp_stdio(
        fixture_entry, fixture_env, env=os.environ | {"DRY_WORKER_WEB": "1"}
    ) as mcp:
        mcp_dry = await mcp_round(
            mcp, "start", backend="agy", task="mcp explicit false", web=False
        )
    assert mcp_dry["status"] == "completed", mcp_dry
    dry_ws = Path(mcp_dry["workspace"])
    assert json.loads((dry_ws / "worker-env.json").read_text()) == {
        "DRY_WORKER_WEB": "0"
    }
    assert mcp_dry["request"]["permissions"]["web"] is False
    assert mcp_dry["request"]["permissions"]["web_search"] == "deny_by_hook"
    assert mcp_dry["warnings"] == []

    monkeypatch.setenv("DRY_WORKER_WEB", "0")
    code, cli_on = run_cli(
        fixture_entry,
        fixture_env,
        "resume",
        **binding(mcp_dry),
        task="cli resume on",
        web=True,
    )
    assert code == 0 and binding(cli_on) == binding(mcp_dry), cli_on
    assert json.loads((dry_ws / "worker-env.json").read_text()) == {
        "DRY_WORKER_WEB": "1"
    }
    assert cli_on["request"]["permissions"]["web_search"] == "native"

    monkeypatch.setenv("DRY_WORKER_WEB", "1")
    code, cli_off = run_cli(
        fixture_entry,
        fixture_env,
        "resume",
        **binding(mcp_dry),
        task="cli resume off",
    )
    assert code == 0 and binding(cli_off) == binding(mcp_dry), cli_off
    assert json.loads((dry_ws / "worker-env.json").read_text()) == {
        "DRY_WORKER_WEB": "0"
    }
    assert cli_off["request"]["permissions"]["web_search"] == "deny_by_hook"

    # 2. MCP start web=True under DRY_WORKER_WEB=0, then MCP resume explicit web=False under 1.
    async with mcp_stdio(
        fixture_entry, fixture_env, env=os.environ | {"DRY_WORKER_WEB": "0"}
    ) as mcp:
        mcp_on = await mcp_round(
            mcp, "start", backend="agy", task="mcp start on", web=True
        )
    assert mcp_on["status"] == "completed", mcp_on
    on_ws = Path(mcp_on["workspace"])
    assert json.loads((on_ws / "worker-env.json").read_text()) == {
        "DRY_WORKER_WEB": "1"
    }
    assert mcp_on["request"]["permissions"]["web_search"] == "native"

    async with mcp_stdio(
        fixture_entry, fixture_env, env=os.environ | {"DRY_WORKER_WEB": "1"}
    ) as mcp:
        mcp_back_off = await mcp_round(
            mcp,
            "resume",
            **binding(mcp_on),
            task="mcp explicit false resume",
            web=False,
        )
    assert mcp_back_off["status"] == "completed", mcp_back_off
    assert binding(mcp_back_off) == binding(mcp_on)
    assert json.loads((on_ws / "worker-env.json").read_text()) == {
        "DRY_WORKER_WEB": "0"
    }
    assert mcp_back_off["request"]["permissions"]["web_search"] == "deny_by_hook"

    # 3. Two concurrent workers sharing the same agy profile receive opposing per-round env values.
    barrier = fixture_env / "worker-barrier"
    barrier.mkdir()
    monkeypatch.setenv("FIXTURE_PROFILE_BARRIER", str(barrier))
    async with mcp_stdio(
        fixture_entry, fixture_env, env=os.environ | {"DRY_WORKER_WEB": "1"}
    ) as mcp:
        off_handle = await mcp.call_task(
            "start", backend="agy", task="parallel off", web=False
        )
        on_handle = await mcp.call_task(
            "start", backend="agy", task="parallel on", web=True
        )
        off_term = await mcp.terminal(off_handle)
        on_term = await mcp.terminal(on_handle)
    off_res = off_term["result"]["structuredContent"]
    on_res = on_term["result"]["structuredContent"]
    assert off_res["status"] == "completed" and on_res["status"] == "completed"
    assert off_res["workspace"] != on_res["workspace"]
    assert json.loads((Path(off_res["workspace"]) / "worker-env.json").read_text()) == {
        "DRY_WORKER_WEB": "0"
    }
    assert json.loads((Path(on_res["workspace"]) / "worker-env.json").read_text()) == {
        "DRY_WORKER_WEB": "1"
    }
    assert off_res["request"]["permissions"]["web_search"] == "deny_by_hook"
    assert on_res["request"]["permissions"]["web_search"] == "native"
    assert off_res["warnings"] == [] and on_res["warnings"] == []

    # Shared hooks.json stays untouched throughout all rounds.
    assert (
        target.read_bytes(),
        target.lstat().st_ino,
        target.lstat().st_mtime_ns,
    ) == before
    assert not lock_file.exists()


@pytest.mark.skipif(
    os.environ.get("DRY_WORKER_TEST_NATIVE_AGY") != "1",
    reason="requires a supported native agy version on macOS or Linux and loopback access",
)
@pytest.mark.asyncio
async def test_agy_native_shared_profile_web_hook_enforcement(tmp_path: Path):
    executable = shutil.which("agy")
    assert executable is not None
    version = await Discovery(BACKENDS).version(executable)
    root = tmp_path.resolve()
    profile = root / "agy"
    profile.mkdir(mode=0o700)

    target = install_web_hook(profile)
    native_settings = profile / ".gemini/antigravity-cli/settings.json"
    native_settings.parent.mkdir(parents=True, exist_ok=True)
    native_settings.write_text(
        json.dumps(
            {
                "modelProvider": "gemini",
                "enableTerminalSandbox": True,
                "toolPermission": "proceed-in-sandbox",
            }
        ),
        encoding="utf-8",
    )
    groups = json.loads(target.read_text(encoding="utf-8"))
    groups["zz-local-sentinel"] = {
        "enabled": True,
        "PreToolUse": [
            {
                "matcher": "^search_web$",
                "hooks": [
                    {
                        "type": "command",
                        "command": 'printf \'%s\' \'{"decision":"deny","reason":"NEXT_POLICY_DENY"}\'',
                    }
                ],
            }
        ],
    }
    target.write_text(json.dumps(groups), encoding="utf-8")
    before = (target.read_bytes(), target.lstat().st_ino, target.lstat().st_mtime_ns)
    assert verify_web_hook(profile).ok

    async def run_probe(name: str, enabled: bool) -> set[str]:
        cwd = root / name
        cwd.mkdir(mode=0o700)
        note = cwd / "note.txt"
        note.write_text(f"LOCAL_NOTE_{name}", encoding="utf-8")
        model = NativeModel("agy")
        model.next_round(
            [
                ("search_web", {"query": "Drydock local fixture"}),
                ("read_file", {"Path": str(note)}),
            ]
        )
        with ThreadingHTTPServer(("127.0.0.1", 0), model.handler()) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                task = TaskResult(
                    backend="agy",
                    executable=executable,
                    version=version,
                    status=Status.PREPARING,
                    effort="backend_default",
                    web=enabled,
                    timeout_s=30,
                    host="fixture",
                    config_dir=str(profile),
                )
                require_web_hook_preflight(task)
                command, _ = AgyAdapter().command(task, cwd)
                assert command.env_overrides and command.env_overrides["HOME"] == str(
                    profile
                )
                command = replace(
                    command,
                    env_overrides=(command.env_overrides or {})
                    | {
                        "GEMINI_API_KEY": "local-fixture",
                        "GOOGLE_GEMINI_BASE_URL": f"http://127.0.0.1:{server.server_port}",
                    },
                )
                output = await asyncio.wait_for(
                    run_native_fixture("agy", command, "Drydock hook probe"), 45
                )
                assert output.returncode == 0, (output.stdout, output.stderr)
                responses = {
                    part["functionResponse"]["name"]: str(
                        part["functionResponse"]["response"]
                    )
                    for req in model.observed[1:]
                    for content in req.get("contents", [])
                    for part in content.get("parts", [])
                    if "functionResponse" in part
                }
                expected_search = (
                    "NEXT_POLICY_DENY"
                    if enabled
                    else "Web access is disabled for this Drydock round."
                )
                assert expected_search in responses["search_web"]
                assert note.read_text(encoding="utf-8") in responses["read_file"]
                return {
                    fn["name"]
                    for group in model.observed[0]["tools"]
                    for fn in group.get("functionDeclarations", [])
                }
            finally:
                server.shutdown()
                thread.join()

    registered_off, registered_on = await asyncio.gather(
        run_probe("off", False),
        run_probe("on", True),
    )
    assert "search_web" in registered_off and "search_web" in registered_on
    assert registered_off & CANDIDATE_WEB_TOOLS == {"search_web"}
    assert registered_on & CANDIDATE_WEB_TOOLS == {"search_web"}
    assert (
        target.read_bytes(),
        target.lstat().st_ino,
        target.lstat().st_mtime_ns,
    ) == before
