import ast
import os
import stat
import sys
from pathlib import Path

from drydock_agents.core.browser.policy import (
    protect_browser_storage,
    unsupported_browser,
)
from drydock_agents.core.browser.round import BrowserBinding
from drydock_agents.core.harness_support import supported_versions, supports
from drydock_agents.core.schemas import TaskResult


def browser_paths(
    task: TaskResult, binding: BrowserBinding, baseline_roots: list[str]
) -> tuple[Path, tuple[Path, ...]]:
    protect_browser_storage(task, binding, tuple(map(Path, baseline_roots)))
    return binding.inbox, (binding.launcher, binding.replies)


def require_browser_version(task: TaskResult) -> None:
    if not supports("codex", "browser", task.version, platform=sys.platform):
        raise unsupported_browser(
            task,
            f"Codex {task.version or 'version unknown'} on {sys.platform} "
            f"is outside the browser support policy. "
            f"Supported versions on macOS and Linux: {supported_versions('codex', 'browser')}.",
        )


def _deny_only(source: str) -> bool:
    # Verify a deliberately small literal subset of the native Starlark syntax.
    # The rules stay in their original native layers and Codex enforces them.
    tree = ast.parse(source)
    for statement in tree.body:
        if not isinstance(statement, ast.Expr) or not isinstance(
            call := statement.value, ast.Call
        ):
            return False
        if (
            not isinstance(call.func, ast.Name)
            or call.args
            or any(item.arg is None for item in call.keywords)
        ):
            return False
        keywords = {item.arg: ast.literal_eval(item.value) for item in call.keywords}
        if len(keywords) != len(call.keywords):
            return False
        if call.func.id == "prefix_rule":
            if keywords.get("decision") != "forbidden":
                return False
        elif call.func.id != "host_executable":
            return False
    return True


def verified_rule_directories(task: TaskResult, layers: object) -> tuple[Path, ...]:
    detail = "Codex effective execution rules could not be verified as deny-only."
    try:
        if not isinstance(layers, list):
            raise ValueError
        folders = []
        kinds = set()
        for layer in layers:
            name = layer["name"]
            kind = name["type"]
            kinds.add(kind)
            if kind == "sessionFlags":
                continue
            if kind == "project":
                folder = Path(name["dotCodexFolder"])
            elif kind in {"user", "system"}:
                folder = Path(name["file"]).parent
            else:
                raise ValueError
            if not folder.is_absolute():
                raise ValueError
            directory = folder.resolve() / "rules"
            if directory.resolve() != directory:
                raise ValueError
            folders.append(directory)
            try:
                entries = list(directory.iterdir())
            except FileNotFoundError:
                continue
            for path in entries:
                if path.suffix != ".rules":
                    continue
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(fd, "rb") as rule:
                    info = os.fstat(fd)
                    if not stat.S_ISREG(info.st_mode) or info.st_size > 65536:
                        raise ValueError
                    contents = rule.read(65537)
                if len(contents) > 65536 or not _deny_only(contents.decode("utf-8")):
                    raise ValueError
        if not {"user", "system"}.issubset(kinds):
            raise ValueError
        return tuple(dict.fromkeys(folders))
    except (
        AttributeError,
        KeyError,
        OSError,
        RuntimeError,
        SyntaxError,
        TypeError,
        ValueError,
    ) as exc:
        raise unsupported_browser(task, detail) from exc
