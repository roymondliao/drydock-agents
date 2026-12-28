"""Harbor installed agents (NativeAgent, DryModeAgent) and offline fixture pair runner."""

from __future__ import annotations

import asyncio
import json
import shlex
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import Any, cast

from harbor.agents.factory import AgentFactory
from harbor.agents.installed.base import BaseInstalledAgent
from harbor.environments.base import BaseEnvironment, ExecResult
from harbor.models.agent.context import AgentContext

from drydock_eval.measure import (
    SCHEMA_VERSION,
    Backend,
    Clock,
    FakeClock,
    FixtureBackend,
    SystemClock,
    TrialResult,
    TrialSpec,
    Usage,
    compute_fingerprint,
    redact_secrets,
)
from drydock_eval.doctor import load_backend
from drydock_eval.report import render_campaign_report
from drydock_eval.store import CampaignStore, StoreError

FIXTURE_INSTRUCTION = "Keep '$HOME' and $(echo hello) literal.\n第二行"


def _validate_agent_args(backend: str, worktree: str) -> str:
    load_backend(backend)
    path = PurePosixPath(worktree)
    if not path.is_absolute() or ".." in path.parts or not path.name:
        raise ValueError("Provide an absolute task directory inside the sandbox")
    return str(path)


def request(instruction: str, path: str) -> str:
    return f"{instruction}\n\nWork in {path}. Use the task's original output paths."


async def _dispatch(agent, environment, args, payload):
    identity = agent.sandbox_digest
    try:
        if identity:
            from .terminal import timed

            args = timed(agent.backend, agent.name(), args, identity)
        start = agent.clock.monotonic_ns()
        result = await agent.exec_as_agent(
            environment,
            command=f"printf '%s' {shlex.quote(payload)} | {shlex.join(args)}",
            cwd=agent.worktree,
        )
        return result, agent.clock.monotonic_ns() - start
    finally:
        # Harbor restores the task network before AGENT_END, so clean up here.
        if identity:
            from .terminal import boundary, container

            cid = container(identity["label"])
            if identity.get("live"):
                from .live import require_tokens, save_login

                try:
                    refreshed = boundary(cid, "clean", agent.backend, agent.name())
                    # Without readable tokens, no scan can clear the container.
                    require_tokens(refreshed, agent.backend)
                    save_login(refreshed, agent.backend)
                except Exception:
                    agent.cleanup_failed = True
                    raise RuntimeError("credential_scan_failed") from None
            else:
                boundary(cid, "clean")
            agent.cleaned_container = cid


def _live_result(agent, data, context):
    from .backends import trial_usage

    mode = "native" if agent.name() == "native" else "dry"
    usage = trial_usage(agent.backend, data.get("usage"), mode)
    agent.live_metadata = dict(
        elapsed_ns=data["elapsed_ns"],
        usage=usage.to_dict(),
        reason=data.get("reason"),
        reported_model=data.get("reported_model"),
        permission_denials=data.get("permission_denials"),
        exit_code=data.get("exit_code"),
        error_kind=data.get("error_kind"),
    )
    context.metadata = agent.live_metadata
    context.n_input_tokens = usage.input
    context.n_cache_tokens = usage.cached
    context.n_output_tokens = usage.output
    if data.get("reason"):
        raise RuntimeError(data["reason"])


# Far above any task limit, so Harbor's task timeout ends both modes alike.
# Drydock's own default of 900 s would cut Dry Mode short on longer tasks.
DRY_TIMEOUT_S = 14400


def dry_argv(backend, worktree, model_name, effort=None):
    args = [
        "dry-worker",
        "start",
        "--backend",
        backend,
        "--json",
        "--input-format",
        "json",
        "--timeout-s",
        str(DRY_TIMEOUT_S),
    ]
    if load_backend(backend).DRY_WORKTREE:
        args.extend(["--worktree", worktree])
    if model_name:
        args.extend(["--model", model_name])
    if effort is not None:
        args.extend(["--effort", effort])
    return args


class DryModeAgent(BaseInstalledAgent):
    @staticmethod
    def name() -> str:
        return "drydock"

    def __init__(
        self,
        *,
        backend: str,
        worktree: str,
        sandbox_digest: dict[str, Any] | None = None,
        clock: Clock | None = None,
        backend_impl: Backend | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.sandbox_digest = sandbox_digest
        self.backend = backend
        self.worktree = _validate_agent_args(backend, worktree)
        self.clock: Clock = clock or SystemClock()
        self.backend_impl: Backend = backend_impl or FixtureBackend(name=backend)

    async def install(self, environment: BaseEnvironment) -> None:
        if self.sandbox_digest:
            from .terminal import install

            await install(environment, self.sandbox_digest, self.backend, self.name())
            return
        await self.exec_as_agent(
            environment,
            command=f"command -v dry-worker && command -v {self.backend}",
            cwd=self.worktree,
        )

    async def run(
        self, instruction: str, environment: BaseEnvironment, context: AgentContext
    ) -> None:
        effort = (self.sandbox_digest or {}).get("effort")
        args = dry_argv(self.backend, self.worktree, self.model_name, effort)
        # The worker starts in a private directory even when --worktree is set.
        payload = json.dumps({"task": request(instruction, self.worktree)})
        result, elapsed_ns = await _dispatch(self, environment, args, payload)
        data = json.loads(result.stdout or "{}")
        if self.sandbox_digest and self.sandbox_digest.get("live"):
            return _live_result(self, data, context)
        if self.sandbox_digest:
            elapsed_ns = data["elapsed_ns"]
            data = data["reply"]
        if data.get("status") != "completed" or data.get("backend") != self.backend:
            raise RuntimeError("Drydock did not complete the requested dispatch")
        metadata = data["metadata"]
        usage = self.backend_impl.parse_usage(data, mode="dry")
        if usage.input is not None:
            context.n_input_tokens = usage.input
        if usage.cached is not None:
            context.n_cache_tokens = usage.cached
        if usage.output is not None:
            context.n_output_tokens = usage.output
        context.metadata = {
            **(context.metadata or {}),
            "backend": self.backend,
            "usage_scope": usage.scope,
            "usage_missing_reason": usage.missing_reason,
            "usage_source": usage.source,
            "usage_precision": usage.precision,
            "worker_elapsed_s": metadata.get("elapsed_s"),
            "elapsed_ns": elapsed_ns,
        }


class NativeAgent(BaseInstalledAgent):
    @staticmethod
    def name() -> str:
        return "native"

    def __init__(
        self,
        *,
        backend: str,
        worktree: str,
        sandbox_digest: dict[str, Any] | None = None,
        clock: Clock | None = None,
        backend_impl: Backend | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.sandbox_digest = sandbox_digest
        self.backend = backend
        self.worktree = _validate_agent_args(backend, worktree)
        self.clock: Clock = clock or SystemClock()
        self.backend_impl: Backend = backend_impl or FixtureBackend(name=backend)

    async def install(self, environment: BaseEnvironment) -> None:
        if self.sandbox_digest:
            from .terminal import install

            await install(environment, self.sandbox_digest, self.backend, self.name())
            return
        await self.exec_as_agent(
            environment,
            command=f"command -v {self.backend}",
            cwd=self.worktree,
        )

    async def run(
        self, instruction: str, environment: BaseEnvironment, context: AgentContext
    ) -> None:
        native_argv = load_backend(self.backend).native_argv
        effort = (self.sandbox_digest or {}).get("effort")
        args = (
            native_argv(self.model_name)
            if effort is None
            else native_argv(self.model_name, effort)
        )
        result, elapsed_ns = await _dispatch(
            self, environment, args, request(instruction, self.worktree)
        )
        output = result.stdout or "{}"
        if (
            not self.sandbox_digest
            and load_backend(self.backend).NATIVE_FORMAT == "jsonl"
        ):
            output = output.strip().splitlines()[-1]
        data = json.loads(output)
        if self.sandbox_digest and self.sandbox_digest.get("live"):
            return _live_result(self, data, context)
        if self.sandbox_digest:
            elapsed_ns = data["elapsed_ns"]
            data = data["reply"]
        if data.get("is_error"):
            raise RuntimeError(redact_secrets(str(data.get("result") or "CLI error")))
        usage = self.backend_impl.parse_usage(data, mode="native")
        if usage.input is not None:
            context.n_input_tokens = usage.input
        if usage.cached is not None:
            context.n_cache_tokens = usage.cached
        if usage.output is not None:
            context.n_output_tokens = usage.output
        context.metadata = {
            **(context.metadata or {}),
            "backend": self.backend,
            "usage_scope": usage.scope,
            "usage_missing_reason": usage.missing_reason,
            "usage_source": usage.source,
            "usage_precision": usage.precision,
            "elapsed_ns": elapsed_ns,
        }


class FixtureEnvironment:
    """Isolated local subprocess environment strictly for the fixed offline fixture."""

    def __init__(self, root: Path, *, include_workspace_root: bool) -> None:
        self.root = root
        self.include_workspace_root = include_workspace_root

    async def exec(self, *, command: str, cwd: str, **kwargs: Any) -> ExecResult:
        if cwd != str(self.root / "task"):
            raise RuntimeError(f"Unexpected fixture cwd: {cwd}")
        env = {
            "PATH": str(self.root / "bin"),
            "HOME": str(self.root),
            "FIXTURE_ACCOUNT_HOME": str(self.root),
        }
        if self.include_workspace_root:
            env["DRY_WORKER_WORKSPACE_ROOT"] = str(self.root / "workspaces")
        process = await asyncio.create_subprocess_exec(
            "/bin/sh",
            "-c",
            command,
            cwd=cwd,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, err = await process.communicate()
        if process.returncode:
            raise RuntimeError(redact_secrets(err.decode() + out.decode()))
        return ExecResult(stdout=out.decode(), stderr=err.decode(), return_code=0)


def _prepare_fixture_account(
    root: Path, *, mode: str, harness: str, harness_script: Path | None = None
) -> Path:
    eval_dir = Path(__file__).resolve().parents[2]
    repo = eval_dir.parent
    python = repo / ".venv/bin/python"
    if not python.is_file():
        raise RuntimeError("Run uv sync --locked in the repository root first.")

    task = root / "task"
    task.mkdir()
    tools = root / "bin"
    tools.mkdir()

    scripts: list[tuple[str, Path]] = [
        (harness, harness_script or (eval_dir / "tests/fixtures/fake_claude.py")),
    ]
    if mode == "dry":
        profiles = root / ".drydock-agents"
        profiles.mkdir(mode=0o700)
        (profiles / harness).mkdir(mode=0o700)
        (profiles / "config.toml").write_text(f'enabled_backends = ["{harness}"]')
        scripts.append(("dry-worker", repo / "tests/fixtures/cli_entry.py"))

    for name, script in scripts:
        tool = tools / name
        tool.write_text(
            f'#!/bin/sh\nexec {shlex.join([str(python), str(script)])} "$@"\n'
        )
        tool.chmod(0o700)
    return task


async def _execute_fixture_trial(
    spec: TrialSpec,
    *,
    order: int,
    fingerprint: str,
    clock: Clock,
    backend: Backend,
    harness_script: Path | None = None,
) -> TrialResult:
    probe = backend.probe()
    started_at = clock.utc_now().isoformat()
    outcome = "failed_execution"
    stage = "execute"
    reason_code: str | None = None
    exit_code: int | None = 1
    reward: float | None = 0.0
    verified = False
    elapsed_ns: int | None = None
    usage = Usage(
        input=None,
        cached=None,
        output=None,
        scope=None,
        precision="unknown",
        source=f"{spec.harness}_json" if spec.mode == "native" else "drydock_json",
        missing_reason="not_completed",
    )

    temp_path: Path | None = None
    with TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir).resolve()
        task = _prepare_fixture_account(
            temp_path,
            mode=spec.mode,
            harness=spec.harness,
            harness_script=harness_script,
        )
        import_path = (
            "drydock_eval.agent:NativeAgent"
            if spec.mode == "native"
            else "drydock_eval.agent:DryModeAgent"
        )
        agent = AgentFactory.create_agent_from_import_path(
            import_path,
            logs_dir=temp_path,
            backend=spec.harness,
            worktree=str(task),
            model_name=spec.model,
            clock=clock,
            backend_impl=backend,
        )
        env = cast(
            BaseEnvironment,
            FixtureEnvironment(temp_path, include_workspace_root=spec.mode == "dry"),
        )
        context = AgentContext()
        try:
            assert isinstance(agent, BaseInstalledAgent)
            await agent.install(env)
            await agent.run(FIXTURE_INSTRUCTION, env, context)
            meta = context.metadata or {}
            elapsed_ns = meta.get("elapsed_ns")
            usage = Usage(
                input=context.n_input_tokens,
                cached=context.n_cache_tokens,
                output=context.n_output_tokens,
                scope=meta.get("usage_scope"),
                precision=str(meta.get("usage_precision", "exact")),
                source=str(meta.get("usage_source", usage.source)),
                missing_reason=meta.get("usage_missing_reason"),
            )
            exit_code = 0
            stage = "verify"
            result_file = task / "result.json"
            if result_file.is_file() and json.loads(result_file.read_text()) == request(
                FIXTURE_INSTRUCTION, str(task)
            ):
                verified = True
                reward = 1.0
                outcome = "passed"
            else:
                outcome = "failed_verification"
                reason_code = "delivery_mismatch"
        except Exception:
            outcome = "failed_execution"
            reason_code = "fixture_command_failed"

    cleaned = temp_path is not None and not temp_path.exists()
    ended_at = clock.utc_now().isoformat()
    return TrialResult(
        campaign=spec.campaign,
        pair_id=spec.pair_id,
        suite=spec.suite,
        task_id=spec.task_id,
        ordinal=spec.ordinal,
        harness=spec.harness,
        mode=spec.mode,
        attempt=spec.attempt,
        run_kind=spec.run_kind,
        fingerprint=fingerprint,
        order=order,
        started_at=started_at,
        ended_at=ended_at,
        elapsed_ns=elapsed_ns,
        image_digest="fixture:local",
        container_id=f"fixture-{spec.mode}-{spec.attempt}",
        model=spec.model,
        effort=spec.effort,
        versions={"cli": probe.cli_version or "unknown", "eval": "task-001"},
        configured={"mode": spec.mode, "model": spec.model, "slots": spec.slots},
        observed={"mode": spec.mode, "model": spec.model, "worktree": "isolated"},
        outcome=outcome,
        stage=stage,
        reason_code=reason_code,
        exit_code=exit_code,
        reward=reward,
        verified=verified,
        cleaned=cleaned,
        usage=usage,
    )


def run_fixture_pair(
    *,
    results_root: Path,
    campaign: str,
    clock: Clock | None = None,
    backend: Backend | None = None,
    slots: int = 2,
    harness_script: Path | None = None,
) -> tuple[list[TrialResult], Path]:
    """Run one offline Native + Dry fixture pair, persist JSONs, and render report.md."""
    store = CampaignStore(results_root, campaign)

    active_clock: Clock = clock or FakeClock(auto_step_ns=1_000_000_000)
    active_backend: Backend = backend or FixtureBackend()
    pair_id = f"fixture-smoke-001-{active_backend.name}"
    fingerprint = compute_fingerprint(
        {
            "suite": "fixture",
            "task_id": "smoke-001",
            "harness": active_backend.name,
            "model": "fixture-model",
            "image_digest": "fixture:local",
            "slots": slots,
            "run_kind": "fixture",
        }
    )

    plan = {
        "schema_version": SCHEMA_VERSION,
        "campaign": campaign,
        "run_kind": "fixture",
        "slots": slots,
        "pairs": [pair_id],
        "harness": active_backend.name,
        "suite": "fixture",
    }
    pair_meta = {
        "schema_version": SCHEMA_VERSION,
        "campaign": campaign,
        "pair_id": pair_id,
        "suite": "fixture",
        "task_id": "smoke-001",
        "ordinal": 1,
        "harness": active_backend.name,
        "fingerprint": fingerprint,
    }

    results: list[TrialResult] = []
    with store.write_lock():
        if store.exists():
            raise StoreError("Campaign already exists")
        store.save_plan(plan)
        store.save_pair(pair_id, pair_meta)
        for order, mode in enumerate(("native", "dry"), start=1):
            spec = TrialSpec(
                campaign=campaign,
                pair_id=pair_id,
                suite="fixture",
                task_id="smoke-001",
                ordinal=1,
                harness=active_backend.name,
                mode=mode,
                attempt=1,
                run_kind="fixture",
                model="fixture-model",
                slots=slots,
            )
            res = asyncio.run(
                _execute_fixture_trial(
                    spec,
                    order=order,
                    fingerprint=fingerprint,
                    clock=active_clock,
                    backend=active_backend,
                    harness_script=harness_script,
                )
            )
            store.save_result(res)
            results.append(res)
        snapshot = store.load_snapshot()
        report_path = store.write_report(render_campaign_report(snapshot))
    return results, report_path
