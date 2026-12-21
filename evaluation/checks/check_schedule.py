from __future__ import annotations
import asyncio
import unittest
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
