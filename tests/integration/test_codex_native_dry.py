import asyncio
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from codex_acceptance import Codex

from drydock_agents.adapters.codex import CodexAdapter
from drydock_agents.core.schemas import Status, TaskResult

pytestmark = pytest.mark.skipif(
    os.environ.get("DRY_WORKER_TEST_NATIVE_CODEX") != "1",
    reason="opt in to Codex native configuration tests",
)


@pytest.mark.asyncio
async def test_native_codex_effective_mcp_and_startup_context(
    tmp_path: Path, monkeypatch, account_profiles
):
    executable = shutil.which("codex")
    assert executable is not None
    profile = account_profiles / "codex"
    daily = tmp_path / "daily"
    daily.mkdir()
    (daily / "AGENTS.md").write_text("PHASE5_DAILY_INSTRUCTIONS_3823\n")
    cwd = tmp_path / "workspace"
    cwd.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(daily))
    (profile / "config.toml").write_text(
        'model = "fixture-model"\nmodel_reasoning_effort = "medium"\n'
        'sandbox_mode = "read-only"\napproval_policy = "on-request"\n'
        "features.hooks = true\n"
        # Codex 0.179 omits descriptions by default. Keep the control visible.
        "features.omit_skill_descriptions = false\n"
        '[mcp_servers."custom.stdio"]\ncommand="/usr/bin/false"\n'
        '[mcp_servers.off]\ncommand="/usr/bin/false"\nenabled=false\n'
        f'[projects.{json.dumps(str(cwd))}]\ntrust_level = "trusted"\n'
    )
    (profile / "hooks.json").write_text(
        json.dumps(
            {
                "hooks": {
                    "SessionStart": [
                        {"hooks": [{"type": "command", "command": "/usr/bin/true"}]}
                    ]
                }
            }
        )
    )
    (cwd / ".codex").mkdir()
    (cwd / ".codex/config.toml").write_text(
        '[mcp_servers.proxy]\nurl="https://example.invalid/mcp"\n'
    )
    (profile / "AGENTS.md").write_text("PHASE4_GLOBAL_INSTRUCTIONS_6157\n")
    (cwd / "AGENTS.md").write_text("PHASE4_PROJECT_INSTRUCTIONS_2723\n")
    skill = profile / "skills/dry-worker"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: dry-worker\ndescription: PHASE4_SKILL_DESCRIPTION_0861\n---\n"
        "PHASE4_SKILL_BODY_9512\n"
    )

    def run(*args, env=None):
        return subprocess.run(
            (executable, *args),
            cwd=cwd,
            env=env,
            check=True,
            capture_output=True,
            timeout=15,
        ).stdout

    assert b"PHASE5_DAILY_INSTRUCTIONS_3823" in run(
        "debug", "prompt-input", "synthetic input"
    )

    task = TaskResult(
        status=Status.PREPARING,
        backend="codex",
        executable=executable,
        config_dir=str(profile),
        effort="backend_default",
        web=False,
        timeout_s=900,
        host="test",
    )
    command, info = await CodexAdapter().prepare_command(task, cwd)
    assert command.env_overrides is not None
    env = {key: os.environ[key] for key in os.environ if key not in command.env_remove}
    env.update(command.env_overrides)
    listing = json.loads(run("mcp", "list", "--json", env=env))
    assert {server["name"] for server in listing if server["enabled"]} == {
        "custom.stdio",
        "proxy",
    }
    baseline = run("debug", "prompt-input", "synthetic input", env=env)
    assert b"PHASE4_GLOBAL_INSTRUCTIONS_6157" in baseline
    assert b"PHASE4_PROJECT_INSTRUCTIONS_2723" in baseline
    assert b"PHASE4_SKILL_DESCRIPTION_0861" in baseline
    flags = command.argv[4:-1]
    scoped_mcp = json.loads(run("mcp", "list", "--json", *flags, env=env))
    assert {server["name"] for server in scoped_mcp} == {"custom.stdio", "proxy", "off"}
    assert not any(server["enabled"] for server in scoped_mcp)

    observed = run("debug", "prompt-input", *flags, "synthetic input", env=env)
    assert b"PHASE5_DAILY_INSTRUCTIONS_3823" not in observed
    assert b"PHASE4_PROJECT_INSTRUCTIONS_2723" not in observed
    assert b"PHASE4_SKILL_DESCRIPTION_0861" not in observed
    assert b"PHASE4_SKILL_BODY_9512" not in observed
    assert b"PHASE4_GLOBAL_INSTRUCTIONS_6157" in observed
    assert info["context_filter"] == "partial"
    assert "global_agents_instructions" in info["context_limitations"]
    assert "features.hooks=false" in flags

    async def effective_config(overrides):
        process = await asyncio.create_subprocess_exec(
            executable,
            "app-server",
            *overrides,
            cwd=cwd,
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            native = Codex(process)
            await native.request(
                "initialize",
                {
                    "clientInfo": {"name": "dry-config-test", "version": "1"},
                    "capabilities": {"experimentalApi": True},
                },
            )
            await native.request("initialized", {}, notify=True)
            config = await native.request(
                "config/read", {"cwd": str(cwd), "includeLayers": False}
            )
            hooks = await native.request("hooks/list", {"cwds": [str(cwd)]})
            return config["result"]["config"], hooks["result"]["data"][0]["hooks"]
        finally:
            assert process.stdin is not None
            process.stdin.close()
            await asyncio.wait_for(process.wait(), timeout=10)

    native_config, native_hooks = await effective_config(())
    dry_config, dry_hooks = await effective_config(flags)
    assert native_config["features"]["hooks"] is True and native_hooks
    assert dry_config["features"]["hooks"] is False and not dry_hooks
    expected = {
        "sandbox_mode": "read-only",
        "approval_policy": "on-request",
        "model": "fixture-model",
        "model_reasoning_effort": "medium",
    }
    for key, value in expected.items():
        assert dry_config[key] == native_config[key] == value
