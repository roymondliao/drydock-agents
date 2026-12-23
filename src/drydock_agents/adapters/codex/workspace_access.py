import asyncio
import json
import os
from functools import partial
from hashlib import sha256
from pathlib import Path

from drydock_agents.adapters.codex.plugins.browser import (
    browser_paths,
    verified_rule_directories,
)
from drydock_agents.core.adapter import Command, unsupported_workspace_access
from drydock_agents.core.browser.policy import unsupported_browser
from drydock_agents.core.browser.round import BrowserBinding
from drydock_agents.core.execution import run_process
from drydock_agents.core.harness_support import supported_versions, supports
from drydock_agents.core.profiles import profile_command
from drydock_agents.core.schemas import TaskResult, WorkspaceAccess

QUERY_ERRORS = (AttributeError, KeyError, OSError, TypeError, ValueError, TimeoutError)


def require_scoped_version(task: TaskResult) -> None:
    if not supports("codex", "workspace_access", task.version):
        raise unsupported_workspace_access(
            task,
            f"Codex {task.version or 'version unknown'} is outside the workspace access support policy. "
            f"Supported versions: {supported_versions('codex', 'workspace_access')}.",
        )


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False).replace("\x7f", r"\u007f")


async def _exchange_policy(
    method: str, params: dict, stdout: asyncio.StreamReader, stdin: asyncio.StreamWriter
) -> bytes:
    async def send(message: dict) -> None:
        stdin.write(json.dumps(message).encode("utf-8") + b"\n")
        await stdin.drain()

    async def receive(request_id: int) -> bytes:
        while line := await stdout.readline():
            if json.loads(line).get("id") == request_id:
                return line
        raise ValueError("Codex app-server closed its protocol stream.")

    await send(
        {
            "id": 1,
            "method": "initialize",
            "params": {
                "clientInfo": {"name": "drydock-agents", "version": "1"},
                "capabilities": {"experimentalApi": True},
            },
        }
    )
    if "result" not in json.loads(await receive(1)):
        raise ValueError("Codex app-server initialization failed.")
    await send({"method": "initialized", "params": {}})
    await send({"id": 2, "method": method, "params": params})
    return await receive(2)


async def query_app_server(
    task: TaskResult, cwd: Path, config_args: tuple[str, ...], method: str, params: dict
) -> dict:
    query = Command(
        (task.executable, "app-server", *config_args),
        cwd,
        {"DRY_WORKER_DEPTH": "1"},
        exchange_input=partial(_exchange_policy, method, params),
    )
    async with asyncio.timeout(10):
        output = await run_process(profile_command(query, task))
    if output.returncode:
        raise ValueError("Codex app-server exited before reporting the native policy.")
    return json.loads(output.stdout)


def _profile_id(result: dict) -> str | None:
    profile = result.get("activePermissionProfile")
    return profile.get("id") if isinstance(profile, dict) else None


async def _baseline(
    task: TaskResult, cwd: Path, config_args: tuple[str, ...]
) -> tuple[dict, str | None]:
    reply = await query_app_server(
        task,
        cwd,
        config_args,
        "thread/start",
        {
            "cwd": str(cwd),
            "ephemeral": True,
            "threadSource": "exec",
        },
    )
    if error := reply.get("error"):
        raise ValueError(
            error.get("message", "Codex did not return the native policy.")
        )
    result = reply["result"]
    return result["sandbox"], _profile_id(result)


def _legacy_roots(sandbox: dict) -> list[str]:
    paths = sandbox.get("writableRoots", [])
    if not isinstance(paths, list) or not all(
        isinstance(path, str) and Path(path).is_absolute() for path in paths
    ):
        raise ValueError(
            "Codex did not report an absolute baseline writable-root array."
        )
    return paths


def _restore_args(sandbox: dict, profile_id: str | None) -> tuple[str, ...]:
    if profile_id is not None:
        return ("-c", f"default_permissions={_toml_string(profile_id)}")
    modes = {"readOnly": "read-only", "workspaceWrite": "workspace-write"}
    mode = modes.get(sandbox.get("type"))
    if mode is None:
        raise ValueError("Codex cannot restore this legacy sandbox policy explicitly.")
    roots = ", ".join(map(_toml_string, _legacy_roots(sandbox)))
    return (
        "--sandbox",
        mode,
        "-c",
        f"sandbox_workspace_write.writable_roots=[{roots}]",
    )


def _scoped_args(
    name: str,
    access: WorkspaceAccess,
    sandbox: dict,
    profile_id: str | None,
    *,
    task: TaskResult | None = None,
    browser: BrowserBinding | None = None,
    rule_directories: tuple[Path, ...] = (),
) -> tuple[str, ...]:
    mode = sandbox.get("type")
    if mode not in ("readOnly", "workspaceWrite") or profile_id not in (
        None,
        ":read-only",
        ":workspace",
    ):
        raise ValueError(
            "Scoped workspace access requires a native read-only or workspace-write baseline."
        )
    baseline = _legacy_roots(sandbox)
    browser_roots: tuple[str, ...] = ()
    browser_reads: tuple[Path, ...] = ()
    if browser is not None:
        assert task is not None
        inbox, browser_reads = browser_paths(task, browser, baseline)
        browser_roots = (str(inbox),)
    roots = dict.fromkeys((*baseline, access.worktree, access.temp_dir, *browser_roots))
    root_rules = ", ".join(
        f"{_toml_string(path)}=true" for path in roots if path is not None
    )
    prefix = f"permissions.{name}"
    settings = [
        f"default_permissions={_toml_string(name)}",
        f'{prefix}.extends=":workspace"',
        f"{prefix}.workspace_roots={{{root_rules}}}",
        f"{prefix}.network.enabled={str(sandbox.get('networkAccess', False) is True).lower()}",
    ]
    # Carry the native temp exclusions into the named profile. Explicit roots
    # still grant access to the caller's temporary directory.
    temp_rules = []
    for key, path in (
        ("excludeTmpdirEnvVar", ":tmpdir"),
        ("excludeSlashTmp", ":slash_tmp"),
    ):
        if mode == "readOnly" or sandbox.get(key) is True:
            temp_rules.append(f'{_toml_string(path)}="read"')
    temp_rules.extend(
        f'{_toml_string(str(path))}="read"'
        for path in (*browser_reads, *rule_directories)
    )
    if temp_rules:
        settings.append(f"{prefix}.filesystem={{{', '.join(temp_rules)}}}")
    if access.temp_dir is not None:
        settings.append(
            f"shell_environment_policy.set.TMPDIR={_toml_string(access.temp_dir)}"
        )
    if browser is not None:
        settings.append('approval_policy="never"')
    return tuple(arg for setting in settings for arg in ("-c", setting))


async def round_workspace_args(
    task: TaskResult,
    cwd: Path,
    *,
    session_id: str | None,
    access: WorkspaceAccess | None,
    config_args: tuple[str, ...],
    browser: BrowserBinding | None = None,
) -> tuple[str, ...]:
    if not supports("codex", "workspace_access", task.version) or (
        access is None and session_id is None
    ):
        return ()

    name = f"drydock-workspace-{sha256(os.fsencode(cwd)).hexdigest()[:24]}"
    if access is None:
        try:
            reply = await query_app_server(
                task,
                cwd,
                config_args,
                "thread/resume",
                {
                    "threadId": session_id,
                    "excludeTurns": True,
                },
            )
            # The ephemeral grant exists in argv only. A bare native resume
            # rejects its saved profile ID before it can send the model a turn.
            # Other resume outcomes go through the ordinary exec diagnostics.
            message = reply.get("error", {}).get("message", "")
            if f"Could not load saved permission profile `{name}`:" not in message:
                return ()
        except QUERY_ERRORS:
            # Exec also refuses to start a turn when its saved profile is missing.
            return ()

    try:
        rule_directories: tuple[Path, ...] = ()
        if browser is not None:
            reply = await query_app_server(
                task,
                cwd,
                (*config_args, "-c", 'approval_policy="never"'),
                "config/read",
                {"cwd": str(cwd), "includeLayers": True},
            )
            if reply["result"]["config"]["approval_policy"] != "never":
                raise ValueError(
                    "Codex did not apply the no-approval policy for this browser round."
                )
            rule_directories = verified_rule_directories(
                task, reply["result"]["layers"]
            )
        sandbox, profile_id = await _baseline(task, cwd, config_args)
        if access is None:
            return _restore_args(sandbox, profile_id)
        if browser is not None:
            roots = [
                cwd,
                Path(access.worktree),
                *(Path(path) for path in _legacy_roots(sandbox)),
            ]
            if access.temp_dir:
                roots.append(Path(access.temp_dir))
            roots = [root.resolve() for root in roots]
            if any(
                directory.is_relative_to(root) or root.is_relative_to(directory)
                for directory in rule_directories
                for root in roots
            ):
                raise ValueError(
                    "Codex execution rules overlap a writable browser scope."
                )
        return _scoped_args(
            name,
            access,
            sandbox,
            profile_id,
            task=task,
            browser=browser,
            rule_directories=(*rule_directories, cwd / ".codex")
            if browser is not None
            else (),
        )
    except QUERY_ERRORS as exc:
        if browser is not None:
            raise unsupported_browser(
                task, str(exc) or "Codex did not confirm its baseline."
            ) from exc
        raise unsupported_workspace_access(
            task,
            str(exc) or "Codex did not confirm an effective native workspace policy.",
        ) from exc
