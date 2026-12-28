import copy
import json
from pathlib import Path
import tempfile
import unittest

import pytest

from drydock_eval.__main__ import main

from drydock_eval.manifest import MANIFEST_SHA256, load_manifest, validate_manifest
from drydock_eval.plan import TrialSpec, expand, expand_pairs, summarize


class PlanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.manifest = load_manifest()

    def test_load_manifest_pinned_and_counts(self) -> None:
        tasks = self.manifest["tasks"]
        terminal = [t for t in tasks if t["suite"] == "terminal-bench-2.1"]
        humaneval = [t for t in tasks if t["suite"] == "humaneval"]
        self.assertEqual(self.manifest["schema"], 2)
        self.assertEqual(len(tasks), 15)
        self.assertEqual(len(terminal), 10)
        self.assertEqual(len(humaneval), 5)
        self.assertEqual([t["ordinal"] for t in terminal], list(range(1, 11)))
        self.assertEqual([t["ordinal"] for t in humaneval], list(range(1, 6)))

    def test_full_and_filtered_counts(self) -> None:
        all_trials = expand(self.manifest, "pilot")
        summary = summarize(all_trials)
        self.assertEqual(summary["tasks"], 15)
        self.assertEqual(summary["pairs"], 45)
        self.assertEqual(summary["trials"], 90)
        self.assertEqual(summary["started"], 0)
        self.assertEqual(summary["pending_check"], 90)
        self.assertEqual(summary["max_new_trials"], 90)
        self.assertFalse(summary["ready"])
        self.assertEqual(len(expand_pairs(self.manifest, "pilot")), 45)

        single_harness = expand(self.manifest, "pilot", harness="claude")
        self.assertEqual(summarize(single_harness)["pairs"], 15)
        self.assertEqual(len(single_harness), 30)

        task2 = self.manifest["tasks"][1]["task"]
        single_task = expand(
            self.manifest, "pilot", suite="terminal-bench-2.1", task=task2
        )
        self.assertEqual(summarize(single_task)["pairs"], 3)
        self.assertEqual(len(single_task), 6)

        single_pair = expand(
            self.manifest,
            "pilot",
            suite="terminal-bench-2.1",
            task=task2,
            harness="codex",
        )
        self.assertEqual(summarize(single_pair)["pairs"], 1)
        self.assertEqual(len(single_pair), 2)

        he_task = next(
            t["task"] for t in self.manifest["tasks"] if t["suite"] == "humaneval"
        )
        he_pair = expand(
            self.manifest, "pilot", suite="humaneval", task=he_task, harness="claude"
        )
        self.assertEqual(summarize(he_pair)["pairs"], 1)
        self.assertEqual(len(he_pair), 2)

    def test_second_task_starts_codex_dry_without_renumbering(self) -> None:
        task2 = self.manifest["tasks"][1]["task"]
        trials = expand(self.manifest, "pilot", suite="terminal-bench-2.1", task=task2)
        self.assertEqual(
            [(t.harness, t.mode, t.order) for t in trials],
            [
                ("codex", "dry", 7),
                ("agy", "dry", 8),
                ("claude", "dry", 9),
                ("codex", "native", 10),
                ("agy", "native", 11),
                ("claude", "native", 12),
            ],
        )
        self.assertTrue(all(isinstance(t, TrialSpec) for t in trials))

        he_tasks = [
            t["task"] for t in self.manifest["tasks"] if t["suite"] == "humaneval"
        ]
        he_first = expand(self.manifest, "pilot", suite="humaneval", task=he_tasks[0])
        self.assertEqual(
            (he_first[0].harness, he_first[0].mode, he_first[0].order),
            ("claude", "native", 61),
        )
        he_second = expand(self.manifest, "pilot", suite="humaneval", task=he_tasks[1])
        self.assertEqual(
            (he_second[0].harness, he_second[0].mode, he_second[0].order),
            ("codex", "dry", 67),
        )

    def test_summary_after_completed_pair(self) -> None:
        all_trials = expand(self.manifest, "pilot")
        first_pair_id = all_trials[0].pair_id
        records = [
            {
                "pair_id": first_pair_id,
                "mode": "native",
                "stage": "cleaned",
                "outcome": "passed",
            },
            {
                "pair_id": first_pair_id,
                "mode": "dry",
                "stage": "cleaned",
                "outcome": "failed_execution",
            },
        ]
        summary = summarize(all_trials, records)
        self.assertEqual(summary["started"], 2)
        self.assertEqual(summary["pending_check"], 88)
        self.assertEqual(summary["max_new_trials"], 88)

        second_pair_id = all_trials[1].pair_id
        summary_with_unstarted = summarize(
            all_trials,
            [
                *records,
                {"pair_id": second_pair_id, "mode": "native", "status": "blocked"},
            ],
        )
        self.assertEqual(summary_with_unstarted["started"], 2)
        self.assertEqual(summary_with_unstarted["max_new_trials"], 88)

    def test_reject_tampered_or_invalid_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tampered = Path(tmp) / "v1.json"
            bad = copy.deepcopy(self.manifest)
            bad["schema"] = 3
            tampered.write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_manifest(tampered, expected_sha256=MANIFEST_SHA256)

        wrong_schema = copy.deepcopy(self.manifest)
        wrong_schema["schema"] = 3
        with self.assertRaises(ValueError):
            validate_manifest(wrong_schema)

        dup_id = copy.deepcopy(self.manifest)
        dup_id["tasks"][1]["task"] = dup_id["tasks"][0]["task"]
        with self.assertRaises(ValueError):
            validate_manifest(dup_id)

        bad_order = copy.deepcopy(self.manifest)
        bad_order["tasks"][1]["ordinal"] = 3
        with self.assertRaises(ValueError):
            validate_manifest(bad_order)

        swapped_suites = copy.deepcopy(self.manifest)
        swapped_suites["tasks"] = [
            t for t in self.manifest["tasks"] if t["suite"] == "humaneval"
        ] + [t for t in self.manifest["tasks"] if t["suite"] == "terminal-bench-2.1"]
        with self.assertRaises(ValueError):
            validate_manifest(swapped_suites)

        missing_checksum = copy.deepcopy(self.manifest)
        missing_checksum["tasks"][0]["source_sha256"] = ""
        with self.assertRaises(ValueError):
            validate_manifest(missing_checksum)

    def test_reject_invalid_filters_and_empty_selection(self) -> None:
        with self.assertRaises(ValueError):
            expand(
                self.manifest,
                "pilot",
                suite="terminal-bench-2.1",
                task="does-not-exist",
            )
        with self.assertRaises(ValueError):
            expand(self.manifest, "pilot", task=self.manifest["tasks"][0]["task"])
        with self.assertRaises(ValueError):
            expand(self.manifest, "pilot", suite="unknown")
        with self.assertRaises(ValueError):
            expand(self.manifest, "pilot", harness="unknown")
        with self.assertRaises(ValueError):
            expand(self.manifest, "../bad")


if __name__ == "__main__":
    unittest.main()


def test_full_plan_cli(tmp_path, capsys):
    assert main(["plan", "--campaign", "pilot", "--results-dir", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)["trials"] == 90


def test_second_registry_suite(monkeypatch, tmp_path, capsys):
    manifest = load_manifest()
    name = "terminal-bench-9.9"
    spec = dict(manifest["suites"]["terminal-bench-2.1"], dataset="fake/data@9")
    manifest["suites"][name] = spec
    manifest["tasks"].append(dict(manifest["tasks"][0], suite=name, task="fake"))
    monkeypatch.setattr("drydock_eval.manifest.load_manifest", lambda: manifest)
    args = ["plan", "--campaign", "pilot", "--results-dir", str(tmp_path)]
    assert main([*args, "--suite", name]) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["trials"] == 6
    assert {p["suite"] for p in preview["pair_states"]} == {name}
    first = preview["pair_states"][0]["pair_id"]
    spec["revision"] = "changed"
    assert expand(manifest, "pilot", suite=name)[0].pair_id != first


def test_pair_id_includes_suite_name():
    manifest = load_manifest()
    original = expand(manifest, "pilot")[0]
    name = "terminal-bench-9.9"
    manifest["suites"] = {name: manifest["suites"][original.suite]}
    manifest["tasks"] = [dict(manifest["tasks"][0], suite=name)]
    changed = expand(manifest, "pilot")[0]
    assert changed.task == original.task
    assert changed.pair_id.split("-")[-1] != original.pair_id.split("-")[-1]


def test_unknown_suite_cli(capsys):
    assert main(["plan", "--campaign", "pilot", "--suite", "unknown"]) == 2
    error = capsys.readouterr().err
    assert "unknown" in error and "Traceback" not in error


def test_invalid_suites():
    manifest = load_manifest()
    suites = manifest["suites"]
    for name in ("Upper", "bad_name", "a/b", ""):
        with pytest.raises(ValueError, match="invalid suite name"):
            validate_manifest(dict(manifest, suites={name: {}}))
    for spec in ({}, {"acquisition": "unknown"}):
        with pytest.raises(ValueError, match="acquisition"):
            validate_manifest(dict(manifest, suites={"fake": spec}))
    del suites["terminal-bench-2.1"]
    with pytest.raises(ValueError, match="unknown suite"):
        validate_manifest(manifest)
