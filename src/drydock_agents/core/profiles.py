"""Resolve the OS account's worker profile and isolate native child environments."""

import os
import pwd
import stat
from dataclasses import replace
from pathlib import Path

from drydock_agents.core.adapter import Command
from drydock_agents.core.errors import Diagnostic, WorkerError, diagnostic
from drydock_agents.core.schemas import TaskResult

# Strip ambient native login, model, and configuration selectors. Preserve the
# OS environment, including the original PATH, proxy and managed policy inputs.
AMBIENT_PREFIXES = ("ANTHROPIC_", "CLAUDE_CODE_USE_")
AMBIENT_NAMES = frozenset(
    {
        "CLAUDE_CODE_OAUTH_TOKEN",
        "CLAUDE_CODE_OAUTH_TOKEN_FD",
        "CLAUDE_CODE_EFFORT_LEVEL",
        "CLAUDE_CODE_SUBAGENT_MODEL",
        "CLAUDE_CODE_API_KEY",
        "CLAUDE_CODE_API_KEY_FILE_DESCRIPTOR",
        "CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR",
        "CLAUDE_CONFIG_DIR",
        "CLAUDE_SECURESTORAGE_CONFIG_DIR",
        "CLAUDECODE",
        "CLAUDE_CODE_ENTRYPOINT",
        "CODEX_HOME",
        "CODEX_SQLITE_HOME",
        "CODEX_API_KEY",
        "CODEX_ACCESS_TOKEN",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "OPENAI_ORG_ID",
        "OPENAI_PROJECT_ID",
        "OPENAI_IDENTITY_TOKEN_FILE",
        "OPENAI_FEDERATION_RULE_ID",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "AGY_ADC_AUTH",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "GOOGLE_GEMINI_BASE_URL",
        "GEMINI_CLI_HOME",
        "ANTIGRAVITY_CONFIG_REL_DIR",
        "AGY_CLI_CDE_AUTH_ACTION",
        "AGY_CDE_SEAMLESS_AUTH",
        "AGY_CDE_ENTERPRISE_AUTHS",
        "AGY_ACP_ENABLE_GATEWAY_AUTH",
        "AGY_REQUIRE_AUTHENTICATED_UI_BOOTSTRAP",
    }
)
AGY_HOME_NAMES = frozenset(
    {
        "USERPROFILE",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_STATE_HOME",
        "XDG_CACHE_HOME",
        "CLOUDSDK_CONFIG",
    }
)


def account_home() -> Path:
    return Path(pwd.getpwuid(os.getuid()).pw_dir)


def profile_root() -> Path:
    return account_home() / ".drydock-agents"


def profile_directory(backend: str) -> Path:
    path = profile_root() / backend
    if not path.is_absolute():
        raise OSError("OS account home must be absolute")
    return path


def private_directory(directory: Path, *, create: bool = False) -> os.stat_result:
    if create:
        directory.mkdir(mode=0o700, exist_ok=True)
    info = directory.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
        or not os.access(directory, os.R_OK | os.W_OK | os.X_OK)
    ):
        raise OSError("Expected an accessible owner-only profile directory")
    return info


def profile_diagnostic(code: str, task: TaskResult) -> Diagnostic:
    path = task.config_dir or f"~/.drydock-agents/{task.backend}"
    section = {"claude": "claude-code", "codex": "codex", "agy": "antigravity-cli"}[
        task.backend
    ]
    return diagnostic(
        code,
        backend=task.backend,
        host=task.host,
        layer="profile",
        field="config_dir",
        value=path,
        guide=f"docs/Worker-Profiles.md#{section}",
    )


def select_profile(task: TaskResult, *, create: bool = False) -> None:
    try:
        path = profile_directory(task.backend)
        task.config_dir = str(path)
        for directory in (path.parent, path):
            private_directory(directory, create=create)
    except FileNotFoundError as exc:
        raise WorkerError(profile_diagnostic("worker_profile_missing", task)) from exc
    except (KeyError, OSError) as exc:
        raise WorkerError(
            profile_diagnostic("worker_profile_unavailable", task)
        ) from exc


def profile_command(command: Command, task: TaskResult) -> Command:
    if task.config_dir is None:
        return command
    return apply_profile(command, task.backend, Path(task.config_dir))


def apply_profile(command: Command, backend: str, profile_path: Path) -> Command:
    """Point a native child at the given profile instead of ambient settings."""
    names = {
        "claude": ("CLAUDE_CONFIG_DIR", "CLAUDE_SECURESTORAGE_CONFIG_DIR"),
        "codex": ("CODEX_HOME",),
        "agy": ("HOME",),
    }[backend]
    excluded = AMBIENT_NAMES
    if backend == "agy":
        excluded |= AGY_HOME_NAMES
    filtered = frozenset(
        name
        for name in os.environ
        if name in excluded or name.startswith(AMBIENT_PREFIXES)
    )
    # Some native components also consult HOME. Tie it to the OS account
    # rather than accepting the invoking host's HOME as a configuration route.
    home = profile_path if backend == "agy" else profile_path.parent.parent
    return replace(
        command,
        env_overrides=(command.env_overrides or {})
        | {"HOME": str(home)}
        | dict.fromkeys(names, str(profile_path)),
        env_remove=filtered,
    )
