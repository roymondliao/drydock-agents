import json
import re
import shlex
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pytest

from drydock_agents.adapters.agy import adapter as agy
from drydock_agents.adapters.agy.workspace_access import _global_rules
from drydock_agents.adapters.claude.adapter import ClaudeAdapter
from drydock_agents.adapters.codex import (
    adapter as codex,
    workspace_access as codex_scope,
)
from drydock_agents.adapters.codex.plugins.browser import verified_rule_directories
from drydock_agents.core.browser import BrowserBinding
from drydock_agents.core.errors import WorkerError
from drydock_agents.core.schemas import Status, TaskResult, WorkspaceAccess

VERSIONS = {"codex": "0.172.0", "claude": "2.1.335", "agy": "1.5.22"}
LOCAL_VERSIONS = {"codex": "0.174.0", "claude": "2.1.336", "agy": "1.5.24"}


@pytest.fixture
def browser_paths(monkeypatch):
    for module in (
        "drydock_agents.adapters.codex.plugins.browser",
        "drydock_agents.adapters.claude.plugins.browser",
        "drydock_agents.adapters.agy.plugins.browser",
    ):
        monkeypatch.setattr(
            import_module(module), "sys", SimpleNamespace(platform="darwin")
        )
    with TemporaryDirectory(prefix=".browser-policy-", dir=Path.cwd()) as path:
        root = Path(path).resolve()
        cwd, worktree, zone, profile = (
            root / name for name in ("private", "checkout", "control/round", "profile")
        )
        for directory in cwd, worktree, zone, profile:
            directory.mkdir(parents=True)
        (cwd / ".git").mkdir()
        (zone / "inbox").mkdir()
        (zone / "replies").mkdir()
        (zone / "request.sh").write_text("fixture")
        yield (
            cwd,
            profile,
            WorkspaceAccess(
                worktree=str(worktree), test_argv=["pnpm", "run", "test:e2e"]
            ),
            BrowserBinding(
                zone / "request.sh",
                zone / "inbox",
                zone / "replies",
            ),
        )


def task_for(backend, *, web=False, profile=None):
    return TaskResult(
        backend=backend,
        executable=backend,
        version=VERSIONS[backend],
        status=Status.PREPARING,
        effort="backend_default",
        web=web,
        timeout_s=900,
        host="fixture",
        config_dir=str(profile) if profile else None,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", VERSIONS)
@pytest.mark.parametrize("local_versions", [False, True])
@pytest.mark.parametrize("session_id", [None, "prior-session"])
@pytest.mark.parametrize("web", [False, True])
@pytest.mark.parametrize("browser", [False, True])
async def test_browser_policy_composes_with_web_and_resume(
    browser_paths, monkeypatch, backend, session_id, web, browser, local_versions
):
    cwd, profile, access, binding = browser_paths
    task = task_for(backend, web=web, profile=profile)
    if local_versions:
        task.version = LOCAL_VERSIONS[backend]
    options = {"session_id": session_id, "workspace_access": access}
    if browser:
        options["browser"] = binding
    if backend == "codex":

        async def mock_query(task, cwd, config_args, method, params):
            if method == "config/read":
                assert 'approval_policy="never"' in config_args
                return {
                    "result": {
                        "config": {"approval_policy": "never"},
                        "layers": [
                            {
                                "name": {
                                    "type": "user",
                                    "file": str(profile / "config.toml"),
                                }
                            },
                            {
                                "name": {
                                    "type": "system",
                                    "file": "/etc/codex/config.toml",
                                }
                            },
                        ],
                    }
                }
            assert method == "thread/start"
            return {
                "result": {
                    "sandbox": {"type": "readOnly"},
                    "activePermissionProfile": {"id": ":read-only"},
                }
            }

        async def mcp_override(*_):
            return ()

        monkeypatch.setattr(codex_scope, "_query", mock_query)
        monkeypatch.setattr(codex, "_mcp_override", mcp_override)
        command, policy = await codex.CodexAdapter().prepare_command(
            task, cwd, **options
        )
        assert ("resume" in command.argv) == bool(session_id)
        assert policy["web_search"] == ("live" if web else "disabled")
        assert any(str(binding.inbox) in arg for arg in command.argv) is browser
        assert ('approval_policy="never"' in command.argv) is browser
    elif backend == "claude":
        command, policy = await ClaudeAdapter().prepare_command(task, cwd, **options)
        assert ("--resume" in command.argv) == bool(session_id)
        assert ("WebFetch" in policy["requested_tools"]) is web
        assert command.argv.count("--settings") == 1
        settings = json.loads(command.argv[command.argv.index("--settings") + 1])
        launcher = f"Bash({shlex.join(('/bin/sh', str(binding.launcher)))})"
        if browser:
            assert "--restricted" in command.argv and launcher in command.argv
            assert (
                settings["sandbox"]["enabled"]
                and settings["sandbox"]["failIfUnavailable"]
            )
            assert not settings["sandbox"]["allowUnsandboxedCommands"]
            assert settings["sandbox"]["filesystem"]["allowWrite"] == [
                access.worktree,
                str(binding.inbox),
            ]
            assert "Bash(pnpm run test:e2e)" not in command.argv
        else:
            assert launcher not in command.argv and "sandbox" not in settings
            assert "Bash(pnpm run test:e2e)" in command.argv
    else:
        command, policy = agy.AgyAdapter().command(
            task,
            cwd,
            **options,
            existing_deny=("write_file(/protected)",),
            existing_allow=("read_file(/shared-data)",),
        )
        assert ("--conversation" in command.argv) == bool(session_id)
        assert command.session_file and command.session_file[0] == "--settings"
        settings = json.loads(command.session_file[1])
        rules = settings["permissions"]
        assert rules["deny"][:2] == ["write_file(/protected)", "mcp(*)"]
        assert ("read_url(*)" in rules["deny"]) is not web
        assert rules["allow"][0] == "read_file(/shared-data)"
        assert not any(
            rule.startswith(("command(", "unsandboxed(")) for rule in rules["allow"]
        )
        assert (f"write_file({binding.inbox})" in rules["allow"]) is browser
        if browser:
            rule = rules["deny"][-1]
            exact = shlex.join(("/bin/sh", str(binding.launcher)))
            matcher = rule.removeprefix("command(regex:").removesuffix(")")
            assert re.fullmatch(matcher, exact + " extra")
            assert not re.fullmatch(matcher, exact)
            assert not re.fullmatch(
                matcher, exact.replace("request.sh", "requestXsh") + " extra"
            )
            assert "--mode=accept-edits" in command.argv
            assert settings["toolPermission"] == "proceed-in-sandbox"
    assert policy.get("browser") is (True if browser else None)
    assert policy["web"] is web


@pytest.mark.parametrize(
    "effect", ("allow", "default", "dynamic", "prompt", "unknown-layer")
)
def test_codex_browser_rejects_unverified_effective_rules(tmp_path, effect):
    rules = tmp_path / "rules"
    rules.mkdir()
    raw = {
        "allow": 'prefix_rule(pattern=["touch"], decision="allow")',
        "default": 'prefix_rule(pattern=["touch"])',
        "dynamic": 'prefix_rule(pattern=["touch"], decision=choose())',
        "prompt": 'prefix_rule(pattern=["touch"], decision="prompt")',
        "unknown-layer": 'prefix_rule(pattern=["touch"], decision="forbidden")',
    }
    (rules / "policy.rules").write_text(raw[effect])
    layers = [
        {"name": {"type": "user", "file": str(tmp_path / "config.toml")}},
        {"name": {"type": "system", "file": "/etc/codex/config.toml"}},
    ]
    if effect == "unknown-layer":
        layers.append({"name": {"type": "futureManaged"}})
    with pytest.raises(WorkerError) as error:
        verified_rule_directories(task_for("codex"), layers)
    assert error.value.error.code == "browser_policy_unavailable"


def test_claude_refuses_moved_relative_restrictions(browser_paths):
    cwd, profile, access, binding = browser_paths
    (profile / "settings.json").write_text(
        '{"permissions":{"ask":["Edit(./sensitive)"]}}'
    )
    with pytest.raises(WorkerError) as error:
        ClaudeAdapter().command(
            task_for("claude", profile=profile),
            cwd,
            workspace_access=access,
            browser=binding,
        )
    assert error.value.error.code == "browser_policy_unavailable"


def test_claude_leaves_managed_policy_to_harness(browser_paths):
    cwd, profile, access, binding = browser_paths
    (profile / "remote-settings.json").write_text('{"model":"sonnet"}')
    command, _ = ClaudeAdapter().command(
        task_for("claude", profile=profile),
        cwd,
        workspace_access=access,
        browser=binding,
    )
    settings = json.loads(command.argv[command.argv.index("--settings") + 1])
    assert settings["sandbox"]["failIfUnavailable"]
    assert not settings["sandbox"]["allowUnsandboxedCommands"]


@pytest.mark.parametrize(
    "unsafe", ("command(*)", "unsandboxed(*)", "write_file(*)", "write_file(relative)")
)
def test_agy_browser_rejects_broad_native_allow(browser_paths, unsafe):
    cwd, profile, access, binding = browser_paths
    with pytest.raises(WorkerError) as error:
        agy.AgyAdapter().command(
            task_for("agy", profile=profile),
            cwd,
            workspace_access=access,
            browser=binding,
            existing_allow=(unsafe,),
        )
    assert error.value.error.code == "browser_policy_unavailable"


def test_agy_browser_verifies_effective_non_global_groups():
    groups: list[dict] = [
        {"scope": "project"},
        {"scope": "shared"},
        {"scope": "global", "ask": ["write_file(/protected)"]},
    ]
    data: dict = {
        "status": "SUCCESS",
        "command": {
            "name": "permissions",
            "data": {
                "permissions": groups,
            },
        },
    }
    assert _global_rules(
        json.dumps(data).encode(), include_allow=True, browser=True
    ) == (("write_file(/protected)",), ())
    groups[0]["allow"] = ["command(*)"]
    with pytest.raises(ValueError, match="non-global"):
        _global_rules(json.dumps(data).encode(), include_allow=True, browser=True)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "backend,version", [("codex", "0.175.0"), ("claude", "2.2.0"), ("agy", "1.6.0")]
)
async def test_browser_adapters_reject_unlisted_minor(browser_paths, backend, version):
    cwd, profile, access, binding = browser_paths
    task = task_for(backend, profile=profile)
    task.version = version
    options = {"workspace_access": access, "browser": binding}
    with pytest.raises(WorkerError) as error:
        if backend == "codex":
            await codex.CodexAdapter().prepare_command(task, cwd, **options)
        elif backend == "claude":
            ClaudeAdapter().command(task, cwd, **options)
        else:
            agy.AgyAdapter().command(task, cwd, **options)
    assert error.value.error.code == "browser_policy_unavailable"
