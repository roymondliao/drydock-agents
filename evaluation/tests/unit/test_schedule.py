from __future__ import annotations
import asyncio
import os
import signal
import subprocess
import sys
import unittest
from typing import Any
from contextlib import nullcontext
from unittest.mock import AsyncMock, Mock

import pytest

from drydock_eval import live, terminal
from drydock_eval.__main__ import main
from drydock_eval.manifest import load_manifest
from drydock_eval.store import CampaignStore
from drydock_eval.scheduler import ExecResult, SimClock, schedule, trial_key
from drydock_eval.plan import TrialSpec


def _make(
    tasks: int = 3, harnesses: tuple[str, ...] = ("claude", "codex", "agy")
) -> list[TrialSpec]:
    return [
        TrialSpec(f"t{ti}-{h}", "s", f"t{ti}", h, m, ti, i)
        for i, (ti, m, h) in enumerate(
            (ti, m, h)
            for ti in range(1, tasks + 1)
            for m in ("native", "dry")
            for h in harnesses
        )
    ]


class ScheduleTests(unittest.IsolatedAsyncioTestCase):
    async def test_e10_backfill_and_single_task(self) -> None:
        clk, trials = SimClock(), _make(3)
        durs = {
            ("t1", "claude", "native"): 10.0,
            ("t1", "codex", "native"): 2.0,
            ("t1", "agy", "native"): 3.0,
        }
        recs = await schedule(
            trials,
            lambda t: clk.sleep(durs.get((t.task, t.harness, t.mode), 2.0)),
            clock=clk,
        )
        self.assertEqual([r.trial for r in recs], trials)
        by = {(r.trial.task, r.trial.harness, r.trial.mode): r for r in recs}
        self.assertEqual(
            (
                by[("t1", "agy", "native")].started_at,
                by[("t1", "codex", "dry")].started_at,
                by[("t1", "claude", "dry")].started_at,
            ),
            (2.0, 5.0, 10.0),
        )
        self.assertTrue(
            max(
                r.ended_at
                for r in recs
                if r.ended_at is not None
                and r.started_at is not None
                and r.trial.task == "t1"
            )
            <= min(
                r.started_at
                for r in recs
                if r.ended_at is not None
                and r.started_at is not None
                and r.trial.task == "t2"
            )
            and max(
                r.ended_at
                for r in recs
                if r.ended_at is not None
                and r.started_at is not None
                and r.trial.task == "t2"
            )
            <= min(
                r.started_at
                for r in recs
                if r.ended_at is not None
                and r.started_at is not None
                and r.trial.task == "t3"
            )
        )

    async def test_alias_exclusive_and_single_slot(self) -> None:
        clk, trials = SimClock(), _make(1, ("codex", "codex2", "agy"))[:3]
        recs = await schedule(
            trials,
            lambda _: clk.sleep(2.0),
            clock=clk,
            sources={"codex": "oai", "codex2": "oai"},
            slot_costs={trial_key(trials[2]): 2},
        )
        assert recs[1].started_at is not None and recs[0].ended_at is not None
        assert recs[2].started_at is not None and recs[1].ended_at is not None
        self.assertTrue(
            recs[1].started_at >= recs[0].ended_at
            and recs[2].started_at >= recs[1].ended_at
        )
        c1 = SimClock()
        s1 = await schedule(trials[:2], lambda _: c1.sleep(2.0), clock=c1, max_slots=1)
        assert s1[1].started_at is not None and s1[0].ended_at is not None
        self.assertGreaterEqual(s1[1].started_at, s1[0].ended_at)

    async def test_skips_unknown_residual_and_limits(self) -> None:
        clk, trials, seen = SimClock(), _make(1), []

        async def exe(t: TrialSpec) -> ExecResult:
            seen.append(trial_key(t))
            if t.order == 3:
                raise RuntimeError("crash")
            await clk.sleep(1.0)
            return ExecResult(residual=(t.order == 4))

        recs = await schedule(
            trials,
            exe,
            clock=clk,
            prior_states={
                trial_key(trials[0]): "completed",
                trial_key(trials[1]): "unknown",
            },
            slot_costs={
                trial_key(trials[2]): None,
                trial_key(trials[3]): 2,
                trial_key(trials[4]): 2,
            },
        )
        self.assertEqual(
            ([r.status for r in recs], seen),
            (
                ["skipped", "unknown", "blocked", "unknown", "deferred", "deferred"],
                [trial_key(trials[3])],
            ),
        )
        c2, rl_trials, n = SimClock(), _make(1, ("codex", "agy"))[:2], [0]

        async def rl(_: TrialSpec) -> ExecResult:
            n[0] += 1
            await c2.sleep(1.0)
            return ExecResult("rate_limited", 5.0) if n[0] == 1 else ExecResult()

        r1 = await schedule(rl_trials[:1], rl, clock=c2)
        self.assertEqual(
            (r1[0].status, r1[0].attempts, r1[0].started_at), ("rate_limited", 1, 0.0)
        )
        r2 = await schedule(
            rl_trials,
            lambda _: asyncio.sleep(0, ExecResult("rate_limited", 5.0)),
            clock=SimClock(),
        )
        self.assertEqual([r.status for r in r2], ["rate_limited", "rate_limited"])


def mocked(function) -> Any:
    """Expose the mock methods of a patched function to the type checker."""
    return function


REAL_SHARED = live.capacity.shared


@pytest.fixture
def batch(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    folder = live._login_dir(False)
    assert folder
    (folder / ".credentials.json").write_bytes(b"fake-batch-credential")
    monkeypatch.setattr(live.capacity, "shared", lambda harness: nullcontext())
    monkeypatch.setattr(live.capacity, "neighbours", lambda harness: set())
    monkeypatch.setattr(live.proof, "require_record", Mock())
    monkeypatch.setattr(terminal, "resolve", Mock(side_effect=lambda tag, arch: tag))
    monkeypatch.setattr(
        terminal, "preflight", Mock(side_effect=lambda row, src, rt, cache: ("img", rt))
    )
    version = "2.1.357"
    monkeypatch.setattr(
        terminal, "check_tools", Mock(return_value=(version, {"version": version}))
    )
    monkeypatch.setattr(
        terminal, "inspect_image", Mock(return_value={"Config": {"Env": []}})
    )
    monkeypatch.setattr(terminal, "execute", AsyncMock(return_value={"reward": 1}))
    store = CampaignStore(tmp_path / "results", "batch")

    def run(*flags):
        return main(
            [
                "run",
                "--live",
                "--model",
                "sonnet",
                "--campaign",
                "batch",
                "--results-dir",
                str(store.results_root),
                "--harness",
                "claude",
                "--all-selected",
                *flags,
            ]
        )

    return run, store


def test_overlap_recorded(batch, monkeypatch):
    run, store = batch
    # Another batch is seen before the first trial and after the second one.
    seen = iter([{"codex"}, set(), set(), {"agy"}])
    monkeypatch.setattr(
        live.capacity, "neighbours", lambda harness: set(next(seen, set()))
    )
    assert run() == 0
    results = sorted(store.load_snapshot().results, key=lambda r: r.order)
    assert [r.overlaps for r in results[:3]] == [["codex"], ["agy"], []]
    report = store.report_path.read_text()
    assert report.count("overlap=codex") == report.count("overlap=agy") == 1


def test_two_batches_of_the_real_task_list_run_together(batch, monkeypatch, tmp_path):
    run, store = batch
    monkeypatch.setattr(live.capacity.store, "RUN_ROOT", tmp_path / "run")
    monkeypatch.setattr(live.capacity, "docker", Mock(return_value=""))
    monkeypatch.setattr(live.capacity, "shared", REAL_SHARED)
    with REAL_SHARED("codex"):
        assert run() == 0
        assert len(store.load_snapshot().results) == 30
        with REAL_SHARED("agy"), pytest.raises(RuntimeError, match="Capacity"):
            with REAL_SHARED("claude"):
                pass


def test_live_batch(batch):
    run, store = batch
    assert run() == 0
    calls = mocked(terminal.execute).await_args_list
    assert len(calls) == 30
    for i, row in enumerate(load_manifest()["tasks"]):
        pair = calls[2 * i : 2 * i + 2]
        modes = ["native", "dry"] if row["ordinal"] % 2 else ["dry", "native"]
        assert [c.args[2] for c in pair] == modes
        assert all(c.args[1] == row for c in pair)
    assert calls[-1].args[0].as_posix().endswith("humaneval/tasks/humaneval-132")
    assert (
        mocked(terminal.check_tools).call_count
        == mocked(live.proof.require_record).call_count
        == 2
    )
    assert store.report_path.read_text().count("| HumanEval/") == 5
    assert run("--resume") == 0
    assert mocked(terminal.execute).await_count == 30


def test_collect_preflight_errors(batch, capsys):
    run, _ = batch
    mocked(terminal.preflight).side_effect = [
        ValueError("bad hash"),
        RuntimeError("missing image"),
        *[("img", "rt")] * 13,
    ]
    assert run() == 3
    out = capsys.readouterr().out
    assert "bad hash" in out and "missing image" in out
    assert mocked(terminal.preflight).call_count == 15
    mocked(terminal.execute).assert_not_awaited()


@pytest.mark.parametrize("reason", ["rate_limited", "login_unavailable"])
def test_retry_and_primary(batch, reason):
    run, store = batch
    flags = ["--suite", "humaneval"]
    mocked(terminal.execute).side_effect = [{"reward": 0}, {"reason": reason}]
    assert run(*flags) == 3
    assert mocked(terminal.execute).await_count == 2
    assert reason in store.report_path.read_text()
    mocked(terminal.execute).side_effect = None
    assert run(*flags, "--resume") == 0
    snapshot = store.load_snapshot()
    assert len(snapshot.results) == 11
    assert len(snapshot.primary_results()) == 10
    (retry,) = [r for r in snapshot.primary_results() if r.attempt == 2]
    assert retry.mode == "dry" and retry.reward == 1
    primary, appendix = store.report_path.read_text().split("## Appendix")
    assert reason not in primary and reason in appendix
    assert run(*flags, "--resume", "--model", "other") == 2
    assert run(*flags, "--resume", "--effort", "high") == 2
    assert run(*flags, "--resume", "--runtime", "new") == 3
    assert mocked(terminal.execute).await_count == 11


def test_continue_and_stop(batch):
    run, store = batch
    mocked(terminal.execute).side_effect = [
        {"reward": 0},
        {"reason": "timeout"},
        RuntimeError("failed"),
        {"reason": "credential_scan_failed"},
    ]
    assert run() == 3
    assert len(store.load_snapshot().results) == 4
    assert mocked(terminal.execute).await_count == 4


def test_interrupt_then_unknown(batch):
    run, store = batch

    async def interrupt(*args, **kwargs):
        signal.raise_signal(signal.SIGINT)
        await asyncio.sleep(0.01)
        return {"reward": 1}

    mocked(terminal.execute).side_effect = interrupt
    assert run("--suite", "humaneval") == 130
    snapshot = store.load_snapshot()
    assert len(snapshot.results) == 1
    plan = snapshot.plan
    key = plan["selection"][1]
    plan["states"][key] = "dispatching"
    store.save_plan(plan)
    mocked(terminal.execute).side_effect = None
    assert run("--suite", "humaneval", "--resume") == 0
    assert store.load_snapshot().plan["states"][key] == "unknown"
    assert mocked(terminal.execute).await_count == 9


def test_record_version_and_retained_trial(batch, monkeypatch):
    run, store = batch
    flags = ["--suite", "humaneval"]
    path = "/private/run/retained-trials/eval-1"
    mocked(terminal.execute).side_effect = [
        {"reason": "timeout", "retained_trial": path},
        {"reason": "rate_limited"},
    ]
    assert run(*flags) == 3
    snapshot = store.load_snapshot()
    kept = {r.reason_code: r.observed["retained_trial"] for r in snapshot.results}
    assert kept == {"timeout": "eval-1", "rate_limited": None}
    version = snapshot.plan["evaluation_version"]
    assert f"- Evaluation Version: `{version}`" in store.report_path.read_text()
    monkeypatch.setattr(live, "version", lambda name: "9.9.9")
    assert run(*flags, "--resume") == 2
    assert mocked(terminal.execute).await_count == 2


def test_cleanup_failure(batch):
    run, store = batch
    mocked(terminal.execute).side_effect = RuntimeError("cleanup pending")
    assert run() == 3
    (result,) = store.load_snapshot().results
    assert not result.cleaned and result.reason_code == "cleanup_pending"
    assert mocked(terminal.execute).await_count == 1


def test_lost_retry_result_is_unknown(batch):
    run, store = batch
    flags = ["--suite", "humaneval"]
    mocked(terminal.execute).return_value = {"reason": "rate_limited"}
    assert run(*flags) == 3
    plan = store.load_snapshot().plan
    key = plan["selection"][0]
    plan["states"][key] = "dispatching"
    plan["attempt"] = 2
    store.save_plan(plan)
    mocked(terminal.execute).return_value = {"reward": 1}
    assert run(*flags, "--resume") == 0
    assert store.load_snapshot().plan["states"][key] == "unknown"
    assert mocked(terminal.execute).await_count == 10


def test_reuse_image_checks(tmp_path, monkeypatch):
    (tmp_path / "task.toml").write_text('[environment]\ndocker_image="task:1"')
    checks = Mock(return_value="digest")
    verify = Mock()
    monkeypatch.setattr(terminal, "check_task_image", checks)
    monkeypatch.setattr(terminal, "verify_task_source", verify)
    monkeypatch.setattr(
        terminal, "docker", Mock(return_value="io.containerd.snapshotter.v1")
    )
    cache = {}
    for row in load_manifest()["tasks"][-5:]:
        terminal.preflight(row, tmp_path, "runtime", cache)
    assert verify.call_count == 5
    checks.assert_called_once_with("task:1", "linux/arm64")


def test_ctrl_c_spares_running_commands():
    child = """
import signal, subprocess
seen = []
signal.signal(signal.SIGINT, lambda *_: seen.append(1))
running = subprocess.Popen(["sleep", "1"])
print("ready", flush=True)
print(running.wait(), seen, flush=True)
"""
    code = "import sys; from drydock_eval.__main__ import supervise; "
    code += "sys.exit(supervise([sys.executable, '-c', sys.argv[1]]))"
    process = subprocess.Popen(
        [sys.executable, "-c", code, child],
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    assert process.stdout
    assert process.stdout.readline() == "ready\n"
    os.killpg(process.pid, signal.SIGINT)
    assert process.stdout.read() == "0 [1]\n"
    assert process.wait() == 0
