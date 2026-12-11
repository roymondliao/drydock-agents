"""Run the round's fixed test command in a dedicated host process group."""

import asyncio
import os
import shutil
from collections.abc import Callable
from pathlib import Path

from drydock_agents.core import execution
from drydock_agents.core.browser.retention import ProcessState
from drydock_agents.core.execution import _await_cleanup, _reap_group

_ABSENCE_POLL_INTERVAL = 0.01
_ABSENCE_POLL_LIMIT = 0.5


class BrowserCleanupError(OSError):
    pass


def resolve_executable(executable: str, worktree: Path) -> str:
    if "/" in executable:
        path = shutil.which(str(worktree / executable))
    else:
        # Relative PATH entries have the same cwd as the child.
        search_path = os.pathsep.join(
            str(worktree / entry) for entry in os.get_exec_path()
        )
        path = shutil.which(executable, path=search_path)
    if path is None or not Path(path).is_file():
        raise FileNotFoundError(
            f"Test executable is unavailable in {worktree}: {executable!r}"
        )
    # Keep the invoked path, including venv symlinks used to select an environment.
    return path


def _group_probe(pgid: int) -> bool | None:
    """Observe a positive process group via signal 0 without signaling termination.

    Returns True on ESRCH (confirmed absent), False while the group still exists,
    or None when permission or other errors prevent confirmation.
    """
    if type(pgid) is not int or pgid <= 0:
        return None
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        return None
    return False


async def _confirm_group_absent(pgid: int) -> bool:
    status = _group_probe(pgid)
    if status is True:
        return True
    if status is None:
        return False
    # After SIGKILL in _reap_group, give the kernel a brief window to finish
    # tearing down killed descendants while only observing with signal 0.
    deadline = asyncio.get_running_loop().time() + min(
        _ABSENCE_POLL_LIMIT, execution.TERMINATION_GRACE
    )
    while True:
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            return False
        await asyncio.sleep(min(_ABSENCE_POLL_INTERVAL, remaining))
        status = _group_probe(pgid)
        if status is True:
            return True
        if status is None:
            return False


async def run_test(
    executable: str,
    argv: tuple[str, ...],
    worktree: Path,
    log: Path,
    artifacts: Path,
    *,
    record_state: Callable[[ProcessState], None] | None = None,
) -> int:
    def record(state: ProcessState) -> None:
        if record_state is not None:
            record_state(state)

    env = os.environ | {"DRY_WORKER_BROWSER_ARTIFACTS": str(artifacts)}
    # A file descriptor drains both streams directly, including output from
    # descendants that outlive their leader or close their pipes late.
    with log.open("ab") as stream:
        record(ProcessState(state="starting"))

        async def spawn() -> asyncio.subprocess.Process:
            try:
                process = await asyncio.create_subprocess_exec(
                    *argv,
                    executable=executable,
                    cwd=worktree,
                    env=env,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=stream,
                    stderr=asyncio.subprocess.STDOUT,
                    start_new_session=True,
                )
            except OSError:
                record(ProcessState(state="stopped"))
                raise
            if type(process.pid) is int and process.pid > 0:
                record(ProcessState(state="running", pgid=process.pid))
            return process

        launch = asyncio.create_task(spawn())

        async def reap() -> None:
            try:
                process = await launch
            except OSError:
                # The original launch error is handled by the attempt.
                return
            try:
                await _reap_group(process)
            except OSError as exc:
                raise BrowserCleanupError(
                    f"Could not reap browser test process group: {exc}"
                ) from exc
            if await _confirm_group_absent(process.pid):
                record(ProcessState(state="stopped"))

        try:
            process = await asyncio.shield(launch)
            return await process.wait()
        finally:
            await _await_cleanup(asyncio.create_task(reap()))
