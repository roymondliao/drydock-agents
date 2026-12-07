import json
from pathlib import Path

from drydock_agents.adapters.agy.error_handler import (
    auth_failure,
    failure_detail,
    native_error,
)
from drydock_agents.core.adapter import Command, unsupported_workspace_access
from drydock_agents.core.browser.policy import unsupported_browser
from drydock_agents.core.error_rules import NativeError
from drydock_agents.core.errors import (
    WorkerError,
    diagnostic,
    native_error_text,
)
from drydock_agents.core.execution import run_process
from drydock_agents.core.harness_support import supported_versions, supports
from drydock_agents.core.profiles import profile_command, profile_diagnostic
from drydock_agents.core.schemas import TaskResult, WorkspaceAccess


WORKER_ENV = {"DRY_WORKER_DEPTH": "1"}


def _global_rules(
    stdout: bytes, *, include_allow: bool, browser: bool = False
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    reply = json.loads(stdout)
    if reply["status"] != "SUCCESS" or reply["command"]["name"] != "permissions":
        raise ValueError("No native permissions result")
    groups = reply["command"]["data"]["permissions"]
    if not isinstance(groups, list) or not all(
        isinstance(group, dict) for group in groups
    ):
        raise ValueError("Invalid native permissions groups")
    global_rules = [group for group in groups if group.get("scope") == "global"]
    if len(global_rules) != 1:
        raise ValueError("Expected one CLI global permission scope")
    if browser and any(
        group.get("scope") != "global"
        and (
            group.get("scope") not in {"project", "shared"}
            or any(group.get(key) for key in ("allow", "deny", "ask"))
        )
        for group in groups
    ):
        raise ValueError("Cannot verify the effective non-global agy browser rules")
    scopes = (
        ("deny", "allow", "ask")
        if browser
        else (("deny", "allow") if include_allow else ("deny",))
    )
    rules = {}
    for scope in scopes:
        entries = global_rules[0].get(scope, [])
        if not isinstance(entries, list) or not all(
            isinstance(rule, str) for rule in entries
        ):
            raise ValueError(f"Invalid CLI global {scope} rules")
        rules[scope] = tuple(entries)
    # A detached browser round has no approver. Preserve an ask as a refusal
    # when composing the single per-invocation settings payload.
    return (*rules["deny"], *rules.get("ask", ())), rules.get("allow", ())


async def existing_permissions(
    task: TaskResult, cwd: Path, *, include_allow: bool = False, browser: bool = False
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    # Override only slash parsing for this read-only native query. Do not surface
    # the permission listing or parse unrelated settings or permission scopes.
    query = Command(
        (
            task.executable,
            "-p",
            "/permissions",
            "--output-format",
            "json",
            "--settings",
            '{"disableSlashCommands":false}',
        ),
        cwd,
        WORKER_ENV,
    )
    detail = None
    try:
        output = await run_process(profile_command(query, task))
        if output.returncode == 0:
            return _global_rules(
                output.stdout, include_allow=include_allow, browser=browser
            )
        stderr = output.stderr.decode(errors="replace").strip()
        try:
            native = json.loads(output.stdout)
        except ValueError:
            native = None
        if isinstance(native, dict):
            reported = native_error_text(native.get("error"))
        else:
            reported = next(
                (
                    line.strip()
                    for line in output.stdout.decode(errors="replace").splitlines()
                    if auth_failure(line)
                ),
                None,
            )
        detail = failure_detail(reported, stderr)
        if auth_failure(reported or "") or auth_failure(stderr):
            raise WorkerError(
                profile_diagnostic(
                    "worker_profile_authentication_failed", task
                ).model_copy(update={"detail": detail})
            )
        if detail and detail.lower().startswith("failed to start:"):
            error = native_error(NativeError(detail), task)
            raise WorkerError(error)
    except (KeyError, OSError, TypeError, ValueError) as exc:
        if browser:
            raise unsupported_browser(
                task, "Could not verify Agy’s effective permission groups."
            ) from exc
    raise WorkerError(
        diagnostic("agy_permissions_unavailable", backend="agy", detail=detail or None)
    )


def scope_rules(task: TaskResult, access: WorkspaceAccess | None) -> tuple[str, ...]:
    if access is None:
        return ()
    if not supports("agy", "workspace_access", task.version):
        raise unsupported_workspace_access(
            task,
            f"agy {task.version or 'version unknown'} is outside the workspace access support policy. "
            f"Supported versions: {supported_versions('agy', 'workspace_access')}.",
            field="workspace_access.runtime_dirs"
            if access.runtime_dirs
            else "workspace_access",
        )
    requests = [
        ("write_file", access.worktree, "worktree"),
        ("write_file", access.temp_dir, "temp_dir"),
        *(
            ("read_file", path, f"runtime_dirs[{index}]")
            for index, path in enumerate(access.runtime_dirs)
        ),
    ]
    rules = []
    for operation, directory, field in requests:
        if directory is None:
            continue
        if any(not char.isprintable() or char in r"*?[]\()," for char in directory):
            raise unsupported_workspace_access(
                task,
                "agy requires a literal absolute directory for a sandbox mount.",
                field=f"workspace_access.{field}",
            )
        rules.append(f"{operation}({directory})")
    return tuple(rules)
