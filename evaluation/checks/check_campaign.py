from pathlib import Path
import subprocess
import sys
import unittest
from tempfile import TemporaryDirectory
from drydock_eval.__main__ import main
from drydock_eval.capacity import reserve
from drydock_eval.store import CampaignStore


class CampaignTests(unittest.TestCase):
    def test_resume_rerun_and_no_cross_mix(self):
        with TemporaryDirectory() as tmp:
            args = ["run", "--fixture", "--campaign", "pilot", "--results-dir", tmp]
            pair = [
                "--suite",
                "terminal",
                "--task",
                "cancel-async-tasks",
                "--harness",
                "claude",
            ]
            store = CampaignStore(Path(tmp), "pilot")
            self.assertEqual(main(args + pair), 0)
            first = store.load_snapshot().results
            self.assertEqual(len(first), 2)
            self.assertEqual(main(args + pair + ["--resume", "--slots", "1"]), 2)
            self.assertEqual(main(args + ["--resume", "--all-selected"]), 0)
            snapshot = store.load_snapshot()
            self.assertEqual(len(snapshot.results), 90)
            self.assertEqual(len(snapshot.pairs), 45)
            self.assertEqual(
                main(args + ["--rerun", first[0].pair_id, "--mode", "dry"]), 0
            )
            self.assertEqual(len(store.load_snapshot().results), 91)
            md = store.report_path.read_bytes()
            self.assertEqual(
                main(["report", "--campaign", "pilot", "--results-dir", tmp]), 0
            )
            self.assertEqual(md, store.report_path.read_bytes())
            self.assertEqual(main(args + ["--resume", "--all-selected"]), 0)
            self.assertEqual(len(store.load_snapshot().results), 91)

    def test_unknown_not_dispatched(self):
        with TemporaryDirectory() as tmp:
            args = [
                "run",
                "--fixture",
                "--campaign",
                "pilot",
                "--results-dir",
                tmp,
                "--suite",
                "terminal",
                "--task",
                "cancel-async-tasks",
                "--harness",
                "claude",
            ]
            self.assertEqual(main(args), 0)
            store = CampaignStore(Path(tmp), "pilot")
            snapshot = store.load_snapshot()
            pair = snapshot.results[0].pair_id
            for r in snapshot.results:
                store.result_path(pair, r.mode, 1).unlink()
            plan = snapshot.plan
            plan["states"] = {pair + ":native": "dispatching"}
            store.save_plan(plan)
            self.assertEqual(main(args + ["--resume"]), 3)
            self.assertFalse(store.load_snapshot().results)

    def test_capacity_across_processes(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with reserve(root, "claude", "alias"):
                script = """from drydock_eval.capacity import reserve
from pathlib import Path
import sys
try:
    with reserve(Path(sys.argv[1]),'codex','alias'):
        sys.exit(2)
except RuntimeError:
    sys.exit(0)
"""
                subprocess.run([sys.executable, "-c", script, tmp], check=True)
                with reserve(root, "codex", "other"):
                    with self.assertRaises(RuntimeError):
                        with reserve(root, "agy", "third"):
                            self.fail()
            self.assertFalse(list(root.glob("*.json")))

    def test_live_never_dispatches(self):
        with TemporaryDirectory() as tmp:
            self.assertEqual(
                main(
                    [
                        "run",
                        "--live",
                        "--campaign",
                        "live",
                        "--results-dir",
                        tmp,
                        "--all-selected",
                    ]
                ),
                3,
            )
            store = CampaignStore(Path(tmp), "live")
            self.assertFalse(store.load_snapshot().results)
            self.assertIn("Isolation", store.report_path.read_text())
