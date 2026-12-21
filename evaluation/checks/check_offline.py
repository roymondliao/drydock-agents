"""Offline verification suite for TASK-001 (stdlib unittest, no network/Docker/profiles)."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from drydock_eval.__main__ import main
from drydock_eval.measure import (
    SCHEMA_VERSION,
    FixtureBackend,
    Usage,
    redact_secrets,
    sample_trial_result,
)
from drydock_eval.report import rebuild_report, summarize_snapshot
from drydock_eval.store import CampaignStore, StoreError

EVAL_DIR = Path(__file__).resolve().parents[1]


class TestOfflineTask001(unittest.TestCase):
    def test_smoke_script_handoff(self) -> None:
        if str(EVAL_DIR) not in sys.path:
            sys.path.insert(0, str(EVAL_DIR))
        import smoke

        with TemporaryDirectory() as tmp:
            asyncio.run(smoke.smoke(Path(tmp).resolve()))

    def test_cli_fixture_run_and_deterministic_report_rebuild(self) -> None:
        with TemporaryDirectory() as tmp:
            results_dir = Path(tmp) / "results"
            self.assertEqual(
                main(
                    [
                        "run",
                        "--fixture",
                        "--campaign",
                        "demo",
                        "--results-dir",
                        str(results_dir),
                    ]
                ),
                0,
            )

            campaign_dir = results_dir / "demo"
            pair_dir = campaign_dir / "pairs" / "fixture-smoke-001-claude"
            native_json = json.loads((pair_dir / "native" / "1.json").read_text())
            dry_json = json.loads((pair_dir / "dry" / "1.json").read_text())
            for data in (native_json, dry_json):
                self.assertEqual(data["run_kind"], "fixture")
                self.assertEqual(data["outcome"], "passed")
                self.assertTrue(data["verified"])
                self.assertTrue(data["cleaned"])
                self.assertEqual(data["usage"]["input"], 16)
                self.assertEqual(data["usage"]["cached"], 3)
                self.assertEqual(data["usage"]["output"], 7)

            report_file = campaign_dir / "report.md"
            original = report_file.read_text(encoding="utf-8")
            self.assertIn("`fixture`", original)
            for expected in ("16", "3", "13", "7", "23"):
                self.assertIn(expected, original)

            report_file.unlink()
            self.assertFalse(report_file.exists())
            self.assertEqual(
                main(
                    ["report", "--campaign", "demo", "--results-dir", str(results_dir)]
                ),
                0,
            )
            rebuilt = report_file.read_text(encoding="utf-8")
            self.assertEqual(rebuilt, original)

            # Existing campaign must refuse overwrite on normal run.
            self.assertEqual(
                main(
                    [
                        "run",
                        "--fixture",
                        "--campaign",
                        "demo",
                        "--results-dir",
                        str(results_dir),
                    ]
                ),
                2,
            )

    def test_report_does_not_import_harbor(self) -> None:
        with TemporaryDirectory() as tmp:
            results_dir = Path(tmp) / "results"
            self.assertEqual(
                main(
                    [
                        "run",
                        "--fixture",
                        "--campaign",
                        "demo",
                        "--results-dir",
                        str(results_dir),
                    ]
                ),
                0,
            )
            code = (
                "import sys; "
                "from pathlib import Path; "
                "from drydock_eval.__main__ import main; "
                f"rc = main(['report', '--campaign', 'demo', '--results-dir', {str(results_dir)!r}]); "
                "assert rc == 0; "
                "assert 'harbor' not in sys.modules, list(k for k in sys.modules if 'harbor' in k)"
            )
            proc = subprocess.run(
                [sys.executable, "-c", code],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_lld_fixed_metrics_example(self) -> None:
        with TemporaryDirectory() as tmp:
            store = CampaignStore(Path(tmp), "metrics")
            store.save_plan(
                {
                    "schema_version": SCHEMA_VERSION,
                    "campaign": "metrics",
                    "run_kind": "fixture",
                    "slots": 2,
                }
            )
            cases = [
                ("p1", 1, 10_000_000_000, 8_000_000_000, "passed", "passed"),
                ("p2", 2, 20_000_000_000, 30_000_000_000, "passed", "passed"),
                ("p3", 3, 0, 1_000_000_000, "passed", "passed"),
                (
                    "p4",
                    4,
                    5_000_000_000,
                    5_000_000_000,
                    "passed",
                    "failed_verification",
                ),
                ("p5", 5, 5_000_000_000, None, "passed", "rate_limited"),
            ]
            for pid, ordinal, n_ns, d_ns, n_out, d_out in cases:
                store.save_result(
                    sample_trial_result(
                        campaign="metrics",
                        pair_id=pid,
                        ordinal=ordinal,
                        mode="native",
                        elapsed_ns=n_ns,
                        outcome=n_out,
                        verified=n_out == "passed",
                    )
                )
                store.save_result(
                    sample_trial_result(
                        campaign="metrics",
                        pair_id=pid,
                        ordinal=ordinal,
                        mode="dry",
                        elapsed_ns=d_ns,
                        outcome=d_out,
                        verified=d_out == "passed",
                    )
                )

            summary = summarize_snapshot(store.load_snapshot())[0]
            self.assertEqual((summary.native_passed, summary.native_denom), (5, 5))
            self.assertEqual((summary.dry_passed, summary.dry_denom), (3, 4))
            self.assertEqual(summary.non_qualifying["dry"].get("rate_limited"), 1)
            elapsed = next(m for m in summary.metrics if m.name == "elapsed_s")
            self.assertEqual(elapsed.n, 3)
            self.assertEqual(elapsed.native_median, 10.0)
            self.assertEqual(elapsed.dry_median, 8.0)
            self.assertEqual(elapsed.savings_pct_median, -15.0)
            self.assertEqual(elapsed.ratio_n, 2)

    def test_zero_missing_invalid_usage_and_failure(self) -> None:
        backend = FixtureBackend()

        zero = backend.parse_usage(
            {
                "usage": {
                    "input_tokens": 0,
                    "cache_creation_input_tokens": 0,
                    "cache_read_input_tokens": 0,
                    "output_tokens": 0,
                }
            },
            mode="native",
        )
        self.assertEqual((zero.input, zero.cached, zero.output), (0, 0, 0))
        self.assertEqual((zero.uncached(), zero.total()), (0, 0))

        missing = backend.parse_usage({}, mode="dry")
        self.assertIsNone(missing.input)
        self.assertIsNone(missing.uncached())
        self.assertEqual(missing.missing_reason, "missing_usage")

        bad_cache = backend.parse_usage(
            {
                "metadata": {
                    "usage": {
                        "round": {
                            "input_tokens": 5,
                            "cached_input_tokens": 9,
                            "output_tokens": 4,
                        }
                    }
                }
            },
            mode="dry",
        )
        self.assertEqual(bad_cache.input, 5)
        self.assertIsNone(bad_cache.cached)
        self.assertIsNone(bad_cache.uncached())
        self.assertEqual(bad_cache.output, 4)
        self.assertEqual(bad_cache.total(), 9)

        with TemporaryDirectory() as tmp:
            bad_harness = Path(tmp) / "fail_harness.py"
            bad_harness.write_text(
                "import sys\n"
                "if sys.argv[1:] == ['--version']: print('2.1.348 (fixture)'); sys.exit(0)\n"
                "print('private raw text FAKE_SECRET_LEAK_999', file=sys.stderr)\n"
                "sys.exit(1)\n"
            )
            from drydock_eval.agent import run_fixture_pair

            results, report_path = run_fixture_pair(
                results_root=Path(tmp) / "results",
                campaign="failcase",
                harness_script=bad_harness,
            )
            self.assertEqual(
                [r.outcome for r in results], ["failed_execution", "failed_execution"]
            )
            self.assertTrue(all(r.cleaned for r in results))
            text = report_path.read_text(encoding="utf-8")
            self.assertNotIn("FAKE_SECRET_LEAK_999", text)
            self.assertIn("fixture_command_failed", text)
            for record in report_path.parent.rglob("*.json"):
                self.assertNotIn("private raw text", record.read_text())

    def test_secret_redaction_and_rejection_guards(self) -> None:
        fake_secret = "sk-ant-api03-FAKE_SECRET_1234567890"
        self.assertNotIn(fake_secret, redact_secrets(f"leaked {fake_secret}"))

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = CampaignStore(root, "sec")
            store.save_plan(
                {
                    "schema_version": SCHEMA_VERSION,
                    "campaign": "sec",
                    "run_kind": "fixture",
                    "slots": 2,
                }
            )
            res = sample_trial_result(
                campaign="sec",
                mode="native",
                outcome="failed_execution",
                verified=False,
                reason_code=f"Authorization: Bearer {fake_secret}",
                observed={"note": f"token={fake_secret}"},
                usage=Usage(
                    None, None, None, None, "unknown", "claude_json", "missing_usage"
                ),
            )
            saved_path = store.save_result(res)
            with self.assertRaises(StoreError):
                store.save_result(res)
            self.assertNotIn(fake_secret, saved_path.read_text(encoding="utf-8"))
            _, md = rebuild_report(root, "sec")
            self.assertNotIn(fake_secret, md)
            self.assertIn("[REDACTED]", md)

            # Mixing live into fixture campaign must fail.
            live_res = sample_trial_result(campaign="sec", mode="dry", run_kind="live")
            store.save_result(live_res)
            with self.assertRaises(StoreError):
                store.load_snapshot()

            # Invalid campaign names and missing campaigns exit 2.
            self.assertEqual(
                main(["report", "--campaign", "../bad", "--results-dir", tmp]), 2
            )
            self.assertEqual(
                main(["report", "--campaign", "missing", "--results-dir", tmp]), 2
            )


if __name__ == "__main__":
    unittest.main()
