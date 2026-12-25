"""Exercise the Harbor-to-Drydock handoff offline with a synthetic Claude CLI."""

import asyncio
import json
import shlex
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast

from harbor.agents.factory import AgentFactory
from harbor.agents.installed.base import BaseInstalledAgent
from harbor.environments.base import BaseEnvironment, ExecResult
from harbor.models.agent.context import AgentContext


class LocalFixture:
    """Only for this fixed smoke test. Never run benchmark instructions here."""

    def __init__(self, root: Path):
        self.root = root

    async def exec(self, *, command, cwd, **kwargs):
        assert cwd == str(self.root / "task")
        process = await asyncio.create_subprocess_exec(
            "/bin/sh",
            "-c",
            command,
            cwd=cwd,
            env={
                "PATH": str(self.root / "bin"),
                "HOME": str(self.root),
                "FIXTURE_ACCOUNT_HOME": str(self.root),
                "DRY_WORKER_WORKSPACE_ROOT": str(self.root / "workspaces"),
            },
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, err = await process.communicate()
        if process.returncode:
            raise RuntimeError(err.decode() + out.decode())
        return ExecResult(stdout=out.decode(), stderr=err.decode(), return_code=0)


async def smoke(root: Path) -> None:
    repo = Path(__file__).resolve().parents[1]
    python = repo / ".venv/bin/python"
    if not python.is_file():
        raise RuntimeError("Run uv sync --locked in the repository root first.")
    task = root / "task"
    task.mkdir()
    tools = root / "bin"
    tools.mkdir()
    profiles = root / ".drydock-agents"
    profiles.mkdir(mode=0o700)
    (profiles / "claude").mkdir(mode=0o700)
    (profiles / "config.toml").write_text('enabled_backends = ["claude"]')
    for name, script in [
        ("dry-worker", repo / "tests/fixtures/cli_entry.py"),
        ("claude", Path(__file__).with_name("smoke_harness.py")),
    ]:
        tool = tools / name
        tool.write_text(
            f'#!/bin/sh\nexec {shlex.join([str(python), str(script)])} "$@"\n'
        )
        tool.chmod(0o700)

    agent = AgentFactory.create_agent_from_import_path(
        "drydock_eval.agent:DryModeAgent",
        logs_dir=root,
        backend="claude",
        worktree=str(task),
        model_name="fixture-model",
    )
    env = cast(BaseEnvironment, LocalFixture(root))
    context = AgentContext()
    instruction = "Keep '$HOME' and $(echo hello) literal.\n第二行"
    assert isinstance(agent, BaseInstalledAgent)
    await agent.install(env)
    await agent.run(instruction, env, context)
    from drydock_eval.agent import request

    assert json.loads((task / "result.json").read_text()) == request(
        instruction, str(task)
    )
    assert (
        context.n_input_tokens,
        context.n_cache_tokens,
        context.n_output_tokens,
    ) == (16, 3, 7)
    assert context.metadata and context.metadata["usage_scope"] == "round"
    print(
        "PASS: Harbor factory -> DryModeAgent -> Drydock CLI -> fixture -> task file + usage"
    )


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        asyncio.run(smoke(Path(temp).resolve()))
