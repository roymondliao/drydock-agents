import json
import os
import pwd
import shlex
import sys
from pathlib import Path

from drydock_agents.adapters.claude.workspace_access import BASH_RULE_METACHARACTERS
from drydock_agents.core.browser.policy import unsupported_browser
from drydock_agents.core.browser.round import BrowserBinding
from drydock_agents.core.schemas import TaskResult, WorkspaceAccess

VERIFIED_VERSION = "2.1.335"


def verify_browser_account(task: TaskResult, status: dict) -> None:
    if not (
        status.get("authMethod") == "claude.ai"
        and status.get("apiProvider") == "firstParty"
        and status.get("subscriptionType") in {"pro", "max"}
    ):
        raise unsupported_browser(
            task,
            "Claude browser policy is verified only for a personal Pro or Max profile.",
        )
    system = Path("/Library/Application Support/ClaudeCode")
    preferences = Path("/Library/Managed Preferences")
    mdm = "com.anthropic.claudecode.plist"
    paths = [
        system / "managed-settings.json",
        system / "managed-settings.d",
        system / "managed-mcp.json",
        preferences / mdm,
        preferences / pwd.getpwuid(os.getuid()).pw_name / mdm,
    ]
    if task.config_dir is not None:
        paths.append(Path(task.config_dir) / "remote-settings.json")
    for path in paths:
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise unsupported_browser(
                task, "Claude managed settings could not be checked."
            ) from exc
        raise unsupported_browser(
            task, "Claude managed settings require native policy verification."
        )


def _restrictions(task: TaskResult, cwd: Path) -> tuple[dict, dict, dict]:
    permissions: dict = {}
    filesystem: dict[str, list[str]] = {}
    network: dict[str, list[str]] = {}
    # A configured private workspace can sit inside a repository. Preserve
    # restrictions from that project as well as its task-local settings.
    project = next(
        (parent for parent in (cwd, *cwd.parents) if (parent / ".git").exists()), cwd
    )
    sources = [
        directory / ".claude" / name
        for directory in dict.fromkeys((project, cwd))
        for name in ("settings.json", "settings.local.json")
    ]
    if task.config_dir is not None:
        sources.insert(0, Path(task.config_dir) / "settings.json")
    for path in sources:
        try:
            settings = json.loads(path.read_text())
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as exc:
            raise unsupported_browser(
                task, "Could not read existing Claude restrictions."
            ) from exc
        try:
            sandbox = settings.get("sandbox", {})
            if (
                settings.get("permissions", {}).get(
                    "blockReadsOutsideWorkingDirectories"
                )
                is True
            ):
                permissions["blockReadsOutsideWorkingDirectories"] = True
            for target, source, keys in (
                (permissions, settings.get("permissions", {}), ("deny", "ask")),
                (filesystem, sandbox.get("filesystem", {}), ("denyWrite", "denyRead")),
                (network, sandbox.get("network", {}), ("deniedDomains",)),
            ):
                for key in keys:
                    rules = source.get(key, [])
                    if not isinstance(rules, list) or not all(
                        isinstance(rule, str) for rule in rules
                    ):
                        raise ValueError
                    if target is filesystem and any(
                        not Path(rule).is_absolute() for rule in rules
                    ):
                        raise ValueError
                    if target is permissions and any(
                        rule.partition("(")[0].strip()
                        in {"Read", "Edit", "Write", "Grep", "Glob", "NotebookEdit"}
                        and "(" in rule
                        and not rule.partition("(")[2].startswith("//")
                        for rule in rules
                    ):
                        raise ValueError
                    target.setdefault(key, []).extend(rules)
        except (AttributeError, ValueError) as exc:
            raise unsupported_browser(
                task, "Could not interpret existing Claude restrictions."
            ) from exc
    return permissions, filesystem, network


def browser_settings(
    task: TaskResult,
    cwd: Path,
    binding: BrowserBinding,
    access: WorkspaceAccess,
    settings: dict,
) -> tuple[tuple[str, ...], str, str]:
    if sys.platform != "darwin" or task.version != VERIFIED_VERSION:
        raise unsupported_browser(
            task,
            f"Claude Code {task.version or 'version unknown'} has no verified restricted browser policy.",
        )
    path = str(binding.launcher)
    if any(not char.isprintable() or char in BASH_RULE_METACHARACTERS for char in path):
        raise unsupported_browser(
            task, "Claude cannot represent this launcher as an exact Bash rule."
        )
    permissions, filesystem, network = _restrictions(task, cwd)
    settings = settings | {
        "permissions": permissions
        | {
            "denyInsteadOfPrompting": True,
            "blockWritesOutsideWorkingDirectories": True,
        },
        "sandbox": {
            "enabled": True,
            "failIfUnavailable": True,
            "allowUnsandboxedCommands": False,
            "excludedCommands": [],
            "autoAllowBashIfSandboxed": True,
            "filesystem": filesystem
            | {
                "allowWrite": [
                    access.worktree,
                    str(binding.inbox),
                    *([access.temp_dir] if access.temp_dir else []),
                ],
            },
            "network": network,
        },
    }
    return (
        ("--restricted", "--permission-mode", "dontAsk"),
        json.dumps(settings),
        f"Bash({shlex.join(('/bin/sh', path))})",
    )
