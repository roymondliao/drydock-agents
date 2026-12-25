import hashlib
import json
import tempfile
import tomllib
import unittest
from pathlib import Path

from drydock_eval.images import cache_key, prepare_task, tree_sha256, validate_image_ref

DIGEST = "a" * 64
REF = f"repo/task@sha256:{DIGEST}"
TOML = 'version = "1.0"\n[environment]\ndocker_image = "old:1"\ncpus = 1\n'


def _make_task(root: Path, toml: str = TOML) -> dict[str, object]:
    (root / "tests").mkdir(parents=True)
    (root / "task.toml").write_text(toml, encoding="utf-8")
    (root / "tests" / "test_a.py").write_text("assert True\n", encoding="utf-8")
    return {
        "task": "demo",
        "revision": f"sha256:{DIGEST}",
        "source_sha256": tree_sha256(root),
        "verifier_sha256": tree_sha256(root / "tests"),
        "image": "old:1",
        "platform": "linux/amd64",
    }


class CheckImages(unittest.TestCase):
    def test_prepare_overrides_and_inserts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src, dst, src2, dst2 = (
                Path(td) / "s1",
                Path(td) / "d1",
                Path(td) / "s2",
                Path(td) / "d2",
            )
            row = _make_task(src)
            self.assertEqual(prepare_task(row, src, dst, REF), dst)
            self.assertEqual(
                tomllib.loads((dst / "task.toml").read_text())["environment"],
                {"docker_image": REF, "cpus": 1},
            )
            self.assertEqual(tree_sha256(src), row["source_sha256"])
            self.assertEqual(tree_sha256(dst / "tests"), row["verifier_sha256"])
            with self.assertRaises(FileExistsError):
                prepare_task(row, src, dst, REF)
            row2 = _make_task(src2, "[environment]\ncpus = 1\n")
            prepare_task(row2, src2, dst2, REF)
            self.assertEqual(
                tomllib.loads((dst2 / "task.toml").read_text())["environment"][
                    "docker_image"
                ],
                REF,
            )

    def test_rejects_bad_ref_drift_and_symlinks(self) -> None:
        for bad in (
            "repo/task:latest",
            "repo/task@sha256:abc",
            f"@sha256:{DIGEST}",
            f"repo/task@sha256:{'A' * 64}",
        ):
            with self.assertRaises(ValueError):
                validate_image_ref(bad)
        with tempfile.TemporaryDirectory() as td:
            src, dst = Path(td) / "src", Path(td) / "dst"
            row = _make_task(src)
            (src / "extra.txt").write_text("drift", encoding="utf-8")
            with self.assertRaises(ValueError):
                prepare_task(row, src, dst, REF)
            (src / "extra.txt").unlink()
            (src / "tests" / "link").symlink_to(src / "task.toml")
            with self.assertRaises(ValueError):
                tree_sha256(src)

    def test_component_sort_and_cache_key(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for rel, body in (("a-b/x", b"1"), ("a/x", b"2")):
                (root / rel).parent.mkdir(parents=True)
                (root / rel).write_bytes(body)
            expected = json.dumps(
                [
                    ["a/x", hashlib.sha256(b"2").hexdigest()],
                    ["a-b/x", hashlib.sha256(b"1").hexdigest()],
                ],
                separators=(",", ":"),
            ).encode("ascii")
            self.assertEqual(tree_sha256(root), hashlib.sha256(expected).hexdigest())
            row = {
                "task": "t",
                "revision": "r",
                "source_sha256": "s",
                "verifier_sha256": "v",
                "image": "i",
                "platform": "p",
            }
            k1 = cache_key(row, base_digest="sha256:1", extra={"b": 2, "a": 1})
            self.assertEqual(
                k1, cache_key(row, base_digest="sha256:1", extra={"a": 1, "b": 2})
            )
            self.assertNotEqual(
                k1, cache_key(row, base_digest="sha256:2", extra={"a": 1, "b": 2})
            )
            self.assertNotEqual(
                k1,
                cache_key(
                    {**row, "platform": "linux/arm64"},
                    base_digest="sha256:1",
                    extra={"a": 1, "b": 2},
                ),
            )
