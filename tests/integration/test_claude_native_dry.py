"""Opt-in startup checks against the installed Claude CLI and a non-secret profile."""

import json
import os
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

from drydock_agents.adapters.claude import ClaudeAdapter
from drydock_agents.core.schemas import Status, TaskResult


@pytest.mark.skipif(
    os.environ.get("DRY_WORKER_TEST_NATIVE_CLAUDE") != "1",
    reason="opt in to running the installed Claude CLI with a synthetic unauthenticated profile",
)
def test_native_claude_filters_startup_memory_and_keeps_hooks(tmp_path: Path) -> None:
    executable = shutil.which("claude")
    assert executable is not None, "The native test requires Claude on PATH."
    profile = tmp_path / "profile" / ".claude"
    workspace = tmp_path / "workspace"
    project = workspace / ".claude"
    rules = project / "rules"
    profile.mkdir(parents=True)
    rules.mkdir(parents=True)
    instruction_paths = (
        profile / "CLAUDE.md",
        workspace / "CLAUDE.md",
        workspace / "CLAUDE.local.md",
        rules / "startup.md",
    )
    for path in instruction_paths:
        path.write_text("# Synthetic startup instructions.\n", encoding="utf-8")
    scoped_rule = rules / "scoped.md"
    scoped_rule.write_text(
        "---\npaths:\n  - '**/*.txt'\n---\nSynthetic scoped rule.\n",
        encoding="utf-8",
    )

    trace = tmp_path / "instructions.jsonl"
    markers = (tmp_path / "user-hook-ran", tmp_path / "project-hook-ran")
    native_files = {}
    for scope, marker in zip((profile, project), markers, strict=True):
        settings = {
            "sandbox": {
                "enabled": True,
                "failIfUnavailable": True,
                "allowUnsandboxedCommands": False,
            },
            "permissions": {"deny": ["Bash"]},
            "hooks": {
                "SessionStart": [
                    {
                        "hooks": [
                            {
                                "type": "command",
                                "command": f"/usr/bin/touch {shlex.quote(str(marker))}",
                            }
                        ]
                    }
                ],
                "PreToolUse": [
                    {
                        "matcher": "Bash",
                        "hooks": [{"type": "command", "command": "exit 2"}],
                    }
                ],
            },
        }
        if scope == profile:
            settings["hooks"]["InstructionsLoaded"] = [
                {
                    "hooks": [
                        {
                            "type": "command",
                            "command": f"/bin/cat >> {shlex.quote(str(trace))}",
                        }
                    ]
                }
            ]
        settings_path = scope / "settings.json"
        native_files[settings_path] = json.dumps(settings)
        settings_path.write_text(native_files[settings_path], encoding="utf-8")

    task = TaskResult(
        status=Status.PREPARING,
        backend="claude",
        executable=executable,
        model="sonnet",
        effort="backend_default",
        web=False,
        timeout_s=900,
        host="test",
    )
    command, _ = ClaudeAdapter().command(task, workspace)
    option = command.argv.index("--settings")
    overlay = command.argv[option + 1]
    # The fixture uses its own settings directory and passes no credentials.
    # No tools are exposed and no conversation is persisted.
    args = [
        executable,
        "-p",
        "--tools",
        "",
        "--strict-mcp-config",
        "--no-session-persistence",
        "--output-format",
        "stream-json",
        "--verbose",
    ]
    env = {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "SHELL": "/bin/bash",
        "CLAUDE_CONFIG_DIR": str(profile),
    }

    for settings_args in ([], ["--settings", overlay]):
        for marker in (*markers, trace):
            marker.unlink(missing_ok=True)
        observed = subprocess.run(
            [*args, *settings_args],
            cwd=workspace,
            env=env,
            input=b"Reply OK. This is a synthetic startup fixture.\n",
            capture_output=True,
            timeout=15,
            check=False,
        )
        assert observed.returncode != 0
        assert b"Not logged in" in observed.stdout
        assert all(marker.is_file() for marker in markers)
        loaded = (
            {
                Path(json.loads(line)["file_path"]).resolve()
                for line in trace.read_text(encoding="utf-8").splitlines()
            }
            if trace.exists()
            else set()
        )
        for path in instruction_paths:
            assert (path.resolve() in loaded) is (not settings_args), path
        assert scoped_rule.resolve() not in loaded
        for path, contents in native_files.items():
            assert path.read_text(encoding="utf-8") == contents
