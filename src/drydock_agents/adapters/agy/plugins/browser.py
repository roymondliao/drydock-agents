import re
import shlex
import sys
from pathlib import Path

from drydock_agents.core.browser.policy import (
    protect_browser_storage,
    unsupported_browser,
)
from drydock_agents.core.browser.round import BrowserBinding
from drydock_agents.core.harness_support import supported_versions, supports
from drydock_agents.core.schemas import TaskResult


def browser_rules(
    task: TaskResult,
    binding: BrowserBinding,
    existing_allow: tuple[str, ...],
) -> tuple[tuple[str, ...], tuple[str, ...], dict]:
    if not supports("agy", "browser", task.version, platform=sys.platform):
        raise unsupported_browser(
            task,
            f"Agy {task.version or 'version unknown'} on {sys.platform} "
            f"is outside the browser support policy. "
            f"Supported versions on macOS and Linux: {supported_versions('agy', 'browser')}.",
        )
    for rule in existing_allow:
        category, _, target = rule.strip().partition("(")
        category = category.strip().casefold()
        if category in {"command", "unsandboxed"}:
            raise unsupported_browser(
                task,
                "Existing Agy command approvals can authorize execution outside the terminal sandbox.",
            )
        if category == "write_file":
            target = target.removesuffix(")")
            path = Path(target)
            if not path.is_absolute() or any(char in target for char in r"*?[]\(),"):
                raise unsupported_browser(
                    task, "Cannot bound an existing Agy file write rule."
                )
            protect_browser_storage(task, binding, (path,))
        elif category not in {"read_file", "read_url", "execute_url", "mcp"}:
            raise unsupported_browser(task, "Cannot verify an existing Agy allow rule.")
    channel, inbox = map(str, (binding.launcher.parent, binding.inbox))
    if any(not char.isprintable() or char in r"*?[]\()," for char in channel):
        raise unsupported_browser(
            task, "Agy requires a literal path for browser mounts."
        )
    launcher = shlex.join(("/bin/sh", str(binding.launcher)))
    exact = re.escape(launcher).replace("\\ ", " ")
    # A command allow would also approve a bypass. The exact command already
    # runs under proceed-in-sandbox; deny appended arguments at the native layer.
    return (
        (f"read_file({channel})", f"write_file({inbox})"),
        (f"command(regex:^{exact} .+$)",),
        {
            "toolPermission": "proceed-in-sandbox",
            "enableTerminalSandbox": True,
        },
    )
