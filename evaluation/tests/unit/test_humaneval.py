import gzip
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from drydock_eval import humaneval


class HumanEvalTests(unittest.TestCase):
    def test_load_problem_and_checksums(self) -> None:
        rec = {
            "task_id": "HumanEval/0",
            "prompt": "def add(a, b):\n",
            "entry_point": "add",
            "test": "def check(fn):\n    assert fn(1, 2) == 3\n",
            "canonical_solution": "    return a + b\n",
        }
        raw = (json.dumps(rec) + "\n").encode("utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            gz = Path(tmp) / "HumanEval.jsonl.gz"
            gz.write_bytes(gzip.compress(raw))
            digest = humaneval._sha256(gz.read_bytes())
            manifest = {"suites": {"humaneval": {"sha256": digest}}}
            row = {
                "suite": "humaneval",
                "task": "HumanEval/0",
                "source_sha256": humaneval._sha256(raw),
                "verifier_sha256": humaneval._sha256(rec["test"].encode("utf-8")),
                "cpus": 1,
                "memory_mb": 512,
                "platform": "linux/arm64",
            }
            prob = humaneval.load_problem(gz, manifest, row)
            self.assertEqual(
                (prob.task_id, prob.entry_point, prob.memory_mb),
                ("HumanEval/0", "add", 512),
            )
            self.assertFalse(hasattr(prob, "canonical_solution"))
            for bad_m, bad_r in (
                ({"suites": {"humaneval": {"sha256": "0" * 64}}}, row),
                (manifest, {**row, "source_sha256": "0" * 64}),
                (manifest, {**row, "verifier_sha256": "0" * 64}),
            ):
                with self.assertRaises(ValueError):
                    humaneval.load_problem(gz, bad_m, bad_r)

    def test_read_completion_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work, outside = Path(tmp) / "work", Path(tmp) / "outside.py"
            work.mkdir()
            outside.write_bytes(b"    return 0\n")
            with self.assertRaises(FileNotFoundError):
                humaneval.read_completion(work)
            for payload in (
                b"    return a + b\n",
                b"    return (\n",
                b"```python\n    return 1\n```\n",
                b"import os; os.abort()\n",
            ):
                (work / "completion.py").write_bytes(payload)
                self.assertEqual(humaneval.read_completion(work), payload)
            with self.assertRaises(ValueError):
                humaneval.read_completion(work, max_bytes=4)
            (work / "completion.py").unlink()
            (work / "completion.py").symlink_to(outside)
            with self.assertRaises(ValueError):
                humaneval.read_completion(work)

    def test_verify_pass_fail_timeout_infra(self) -> None:
        prob = humaneval.Problem(
            "HumanEval/0",
            "def f():\n",
            "f",
            "def check(c): assert c() == 1\n",
            1,
            2048,
            "linux/arm64",
        )
        digest = "python@sha256:" + "a" * 64
        with patch("drydock_eval.humaneval.subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, b"", b"")
            res = humaneval.verify(prob, b"    return 1\n", digest, 10)
            self.assertEqual(
                (res.passed, res.status, res.timeout_source, res.cleaned),
                (True, "passed", None, True),
            )
            cmd = run.call_args.args[0]
            self.assertTrue(
                {
                    "--rm",
                    "--network",
                    "none",
                    "--memory",
                    "--cpus",
                    "--read-only",
                    digest,
                }.issubset(cmd)
            )
            self.assertIn(b"    return 1\n", run.call_args.kwargs["input"])
            for rc, expected in ((1, "failed"), (125, "infra_error")):
                run.return_value = subprocess.CompletedProcess([], rc, b"", b"err")
                self.assertEqual(
                    humaneval.verify(prob, b"```python\n", digest, 10).status, expected
                )
            run.side_effect = [
                subprocess.TimeoutExpired(cmd, 10),
                subprocess.CompletedProcess([], 0, "", ""),
            ]
            tres = humaneval.verify(prob, b"    while True: pass\n", digest, 10)
            self.assertEqual(
                (tres.passed, tres.status, tres.timeout_source, tres.cleaned),
                (False, "timeout", "verifier", True),
            )
            self.assertEqual(run.call_args_list[-1].args[0][:3], ["docker", "rm", "-f"])
