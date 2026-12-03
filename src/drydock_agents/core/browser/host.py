"""Run the round's fixed test command in a dedicated host process group."""

import asyncio
import os
import shutil
from pathlib import Path

from drydock_agents.core.execution import _await_cleanup, _reap_group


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


async def run_test(
    executable: str, argv: tuple[str, ...], worktree: Path, log: Path, artifacts: Path
) -> int:
    env = os.environ | {"DRY_WORKER_BROWSER_ARTIFACTS": str(artifacts)}
    # A file descriptor drains both streams directly, including output from
    # descendants that outlive their leader or close their pipes late.
    with log.open("ab") as stream:
        launch = asyncio.create_task(
            asyncio.create_subprocess_exec(
                *argv,
                executable=executable,
                cwd=worktree,
                env=env,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=stream,
                stderr=asyncio.subprocess.STDOUT,
                start_new_session=True,
            )
        )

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

        try:
            process = await asyncio.shield(launch)
            return await process.wait()
        finally:
            await _await_cleanup(asyncio.create_task(reap()))
