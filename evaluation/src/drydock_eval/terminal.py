"""Credential-free Harbor trial for the pinned delivery fixture."""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

from .images import prepare_task
from .manifest import load_manifest


def docker(*args: str) -> str:
    return subprocess.check_output(["docker", *args], text=True, timeout=20).strip()


def verify_identity(hostname: str, digest: str) -> str:
    import re

    if not re.fullmatch("[a-f0-9]{12}", hostname):
        raise RuntimeError("Unexpected container hostname")
    cid, actual = docker("inspect", "--format", "{{.Id}} {{.Image}}", hostname).split()
    if actual != digest:
        raise RuntimeError("Image mismatch")
    return cid


async def execute(source: Path, mode: str, digest: str):
    from harbor.trial.trial import Trial
    from harbor.models.trial.config import TrialConfig, AgentConfig, TaskConfig

    row = load_manifest()["tasks"][0]
    cls = {"dry": "DryModeAgent", "native": "NativeAgent"}[mode]
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        path = prepare_task(row, source, root / row["task"], digest)
        config = TrialConfig(
            task=TaskConfig(path=path),
            trials_dir=root / "trials",
            trial_name="eval-" + uuid4().hex[:12],
            agent=AgentConfig(
                import_path=f"drydock_eval.agent:{cls}",
                model_name="fixture-model",
                kwargs={
                    "backend": "claude",
                    "worktree": row["root"],
                    "sandbox_digest": digest,
                },
            ),
        )
        trial = await Trial.create(config)
        result = await trial.run()
        if result.exception_info:
            raise RuntimeError(result.exception_info.exception_type)
        agent = result.agent_result
        if (
            not result.verifier_result
            or not result.verifier_result.rewards
            or not agent
        ):
            raise RuntimeError("missing_result")
        meta = agent.metadata or {}
        cid = meta["container_id"]
        if docker("ps", "-aq", "--filter", "id=" + cid):
            raise RuntimeError("Container cleanup incomplete")
        return dict(
            container_id=cid,
            elapsed_ns=meta["elapsed_ns"],
            reward=result.verifier_result.rewards["reward"],
            input=agent.n_input_tokens,
            cached=agent.n_cache_tokens,
            output=agent.n_output_tokens,
        )
