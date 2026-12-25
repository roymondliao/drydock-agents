"""Offline report tests covering 90-trial, partial, rerun, and median rules."""

from __future__ import annotations

import unittest

from drydock_eval.measure import (
    NON_QUALIFYING_OUTCOMES,
    QUALIFYING_OUTCOMES,
    TrialResult,
    Usage,
    redact_secrets,
)
from drydock_eval.report import render_campaign_report, summarize_snapshot
from drydock_eval.store import CampaignSnapshot, StoreError

FAIL = next(o for o in sorted(QUALIFYING_OUTCOMES) if o != "passed")
NON_Q = (
    "blocked"
    if "blocked" in NON_QUALIFYING_OUTCOMES
    else sorted(NON_QUALIFYING_OUTCOMES)[0]
)


def _usage(inp: int | None = 16, cached: int | None = 3, out: int | None = 7) -> Usage:
    return Usage(
        input=inp,
        cached=cached,
        output=out,
        scope="round",
        precision="exact",
        source="fixture",
    )


def _trial(
    *,
    pair_id: str = "p-001",
    suite: str = "tb2",
    ordinal: int = 1,
    harness: str = "claude",
    mode: str = "native",
    attempt: int = 1,
    run_kind: str = "fixture",
    fingerprint: str = "fp-001",
    elapsed_ns: int | None = 1_000_000_000,
    outcome: str = "passed",
    usage: Usage | None = None,
    reason_code: str | None = None,
) -> TrialResult:
    qualifying = outcome in QUALIFYING_OUTCOMES
    return TrialResult(
        campaign="demo",
        pair_id=pair_id,
        suite=suite,
        task_id=pair_id,
        ordinal=ordinal,
        harness=harness,
        mode=mode,
        attempt=attempt,
        run_kind=run_kind,
        fingerprint=fingerprint,
        order=1 if mode == "native" else 2,
        started_at="2026-01-01T00:00:00+00:00",
        ended_at="2026-01-01T00:00:01+00:00",
        elapsed_ns=elapsed_ns,
        image_digest="fixture:local",
        container_id=f"fixture-{mode}-{attempt}",
        model="fixture-model",
        effort=None,
        versions={"cli": "2.1.348 (fixture)", "eval": "task-001"},
        configured={"mode": mode, "model": "fixture-model"},
        observed={"mode": mode, "model": "fixture-model"},
        outcome=outcome,
        stage="verify" if qualifying else "execute",
        reason_code=reason_code,
        exit_code=0 if outcome == "passed" else 1,
        reward=1.0 if outcome == "passed" else 0.0,
        verified=qualifying,
        cleaned=True,
        usage=usage or _usage(),
    )


def _snap(results: list[TrialResult], *, run_kind: str = "fixture") -> CampaignSnapshot:
    return CampaignSnapshot(
        campaign="demo",
        run_kind=run_kind,
        slots=2,
        plan={"schema_version": 1},
        pairs={},
        results=results,
    )


class ReportTests(unittest.TestCase):
    def test_90_trials_six_groups_and_order_independence(self) -> None:
        harnesses = ("agy", "claude", "codex")
        suites = (("swebench", 10), ("tb2", 5))
        outcomes = (
            ("passed", "passed"),
            ("passed", FAIL),
            (FAIL, "passed"),
            (FAIL, FAIL),
        )
        results: list[TrialResult] = []
        ordinal = 0
        for h in harnesses:
            for suite, count in suites:
                for i in range(count):
                    ordinal += 1
                    n_out, d_out = outcomes[i % 4]
                    pid = f"{h}-{suite}-{i}"
                    results.append(
                        _trial(
                            pair_id=pid,
                            suite=suite,
                            ordinal=ordinal,
                            harness=h,
                            mode="native",
                            outcome=n_out,
                        )
                    )
                    results.append(
                        _trial(
                            pair_id=pid,
                            suite=suite,
                            ordinal=ordinal,
                            harness=h,
                            mode="dry",
                            outcome=d_out,
                        )
                    )

        self.assertEqual(len(results), 90)
        summaries = summarize_snapshot(_snap(results))
        self.assertEqual(
            [(g.harness, g.suite) for g in summaries],
            [(h, s) for h in harnesses for s, _ in suites],
        )
        self.assertEqual(summaries, summarize_snapshot(_snap(list(reversed(results)))))
        md = render_campaign_report(_snap(results))
        self.assertIn("Fixture run", md)
        self.assertNotIn("## Appendix: Reruns", md)

    def test_lld_percentage_medians_missing_and_zero_baseline(self) -> None:
        sec = 1_000_000_000
        cases = (
            ("p1", 5 * sec, 5 * sec, _usage(100, 0, 10), _usage(80, 0, 10)),
            ("p2", 10 * sec, 8 * sec, _usage(100, 10, 10), _usage(None, 5, 10)),
            ("p3", 20 * sec, 17 * sec, _usage(200, 20, 10), _usage(150, 10, 10)),
        )
        results = [
            _trial(pair_id=pid, ordinal=i, mode=mode, elapsed_ns=ns, usage=u)
            for i, (pid, n_ns, d_ns, n_u, d_u) in enumerate(cases, start=1)
            for mode, ns, u in (("native", n_ns, n_u), ("dry", d_ns, d_u))
        ]
        metrics = {m.name: m for m in summarize_snapshot(_snap(results))[0].metrics}
        self.assertEqual((metrics["elapsed_s"].n, metrics["elapsed_s"].ratio_n), (3, 3))
        self.assertEqual(metrics["elapsed_s"].native_median, 10.0)
        self.assertEqual(metrics["elapsed_s"].dry_median, 8.0)
        self.assertEqual(metrics["elapsed_s"].savings_pct_median, 15.0)
        self.assertEqual((metrics["cached"].n, metrics["cached"].ratio_n), (3, 2))
        self.assertEqual((metrics["input"].n, metrics["input"].ratio_n), (2, 2))

    def test_partial_independent_denominators_and_blocked_harness(self) -> None:
        results = [
            _trial(pair_id="p1", ordinal=1, mode="native", outcome="passed"),
            _trial(pair_id="p1", ordinal=1, mode="dry", outcome="passed"),
            _trial(pair_id="p2", ordinal=2, mode="native", outcome="passed"),
            _trial(pair_id="p2", ordinal=2, mode="dry", outcome=NON_Q),
            _trial(pair_id="p3", ordinal=3, mode="dry", outcome=FAIL),
            _trial(
                pair_id="p4",
                ordinal=4,
                mode="native",
                fingerprint="fp-a",
                outcome="passed",
            ),
            _trial(
                pair_id="p4",
                ordinal=4,
                mode="dry",
                fingerprint="fp-b",
                outcome="passed",
            ),
            _trial(
                pair_id="p5", ordinal=5, harness="codex", mode="native", outcome=NON_Q
            ),
            _trial(pair_id="p5", ordinal=5, harness="codex", mode="dry", outcome=NON_Q),
        ]
        groups = {(g.harness, g.suite): g for g in summarize_snapshot(_snap(results))}
        c = groups[("claude", "tb2")]
        self.assertEqual((c.native_passed, c.native_denom), (3, 3))
        self.assertEqual((c.dry_passed, c.dry_denom), (2, 3))
        self.assertEqual((c.both_passed, c.incomplete), (1, 3))
        self.assertEqual(c.non_qualifying["dry"][NON_Q], 1)
        x = groups[("codex", "tb2")]
        self.assertEqual(
            (x.native_denom, x.dry_denom, x.both_passed, x.incomplete), (0, 0, 0, 1)
        )
        self.assertTrue(
            all(m.n == 0 and m.savings_pct_median is None for m in x.metrics)
        )
        md = render_campaign_report(_snap(results))
        self.assertIn("| 0/0 | 0/0 |", md)
        self.assertIn("Non-qualifying outcomes:", md)

    def test_reruns_excluded_from_primary_and_in_appendix(self) -> None:
        results = [
            _trial(pair_id="p1", mode="native", attempt=1, outcome=FAIL),
            _trial(pair_id="p1", mode="dry", attempt=1, outcome=FAIL),
            _trial(pair_id="p1", mode="native", attempt=2, outcome="passed"),
            _trial(pair_id="p1", mode="dry", attempt=2, outcome="passed"),
        ]
        g = summarize_snapshot(_snap(results))[0]
        self.assertEqual(
            (g.native_passed, g.dry_passed, g.both_passed, g.both_failed), (0, 0, 0, 1)
        )
        md = render_campaign_report(_snap(results))
        self.assertIn("## Appendix: Reruns", md)
        self.assertIn("| p1 | dry | 2 | passed |", md)

    def test_rejects_mixed_run_kind_and_redacts_secret(self) -> None:
        with self.assertRaises(StoreError):
            summarize_snapshot(_snap([_trial(run_kind="live")], run_kind="fixture"))
        raw = "token sk-ant-api03-1234567890abcdefghijklmnop"
        md = render_campaign_report(_snap([_trial(reason_code=raw)]))
        self.assertIn(redact_secrets(raw), md)
        if redact_secrets(raw) != raw:
            self.assertNotIn(raw, md)


if __name__ == "__main__":
    unittest.main()
