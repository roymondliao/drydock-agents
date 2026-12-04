import shlex

from drydock_agents.core.adapter import unsupported_workspace_access
from drydock_agents.core.harness_support import supported_versions, supports
from drydock_agents.core.schemas import TaskResult, WorkspaceAccess

FILE_RULE_METACHARACTERS = frozenset(r"*?[]!\(),")
BASH_RULE_METACHARACTERS = FILE_RULE_METACHARACTERS | frozenset("${}|&;<>`'\"")


def _exact_rule_input(
    task: TaskResult, value: str, field: str, metacharacters: frozenset[str]
) -> str:
    if any(not char.isprintable() or char in metacharacters for char in value):
        raise unsupported_workspace_access(
            task,
            "Claude permission syntax cannot safely represent this value as a literal.",
            field=f"workspace_access.{field}",
        )
    return value


def workspace_rules(
    task: TaskResult, access: WorkspaceAccess | None
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    if access is None:
        return (), ()
    if not supports("claude", "workspace_access", task.version):
        raise unsupported_workspace_access(
            task,
            f"Claude Code {task.version or 'version unknown'} is outside the workspace access support policy. "
            f"Supported versions: {supported_versions('claude', 'workspace_access')}.",
        )

    worktree = _exact_rule_input(
        task, access.worktree, "worktree", FILE_RULE_METACHARACTERS
    )
    argv = ("--add-dir", worktree)
    if access.temp_dir is not None and access.temp_dir != worktree:
        argv += ("--add-dir", access.temp_dir)
    rules = (f"Edit(/{worktree.rstrip('/')}/**)",)
    if access.test_argv is not None:
        _exact_rule_input(task, worktree, "worktree", BASH_RULE_METACHARACTERS)
        test_command = shlex.join(
            _exact_rule_input(
                task, arg, f"test_argv[{index}]", BASH_RULE_METACHARACTERS
            )
            for index, arg in enumerate(access.test_argv)
        )
        rules += (f"Bash(cd {shlex.quote(worktree)})", f"Bash({test_command})")
    return argv, rules
