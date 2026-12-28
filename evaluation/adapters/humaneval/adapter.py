import gzip
import hashlib
import json
from pathlib import Path
import shutil

from harbor.publisher.packager import Packager

from drydock_eval.images import tree_sha256

TEMPLATES = Path(__file__).with_name("templates")


def convert(source, output, manifest):
    suite_name = "humaneval"
    suite = manifest["suites"][suite_name]
    raw = source.read_bytes()
    if hashlib.sha256(raw).hexdigest() != suite["sha256"]:
        raise ValueError("HumanEval gzip SHA-256 mismatch")
    problems = {}
    for line in gzip.decompress(raw).splitlines():
        problem = json.loads(line)
        problems[problem["task_id"]] = problem
    tasks = [row["task"] for row in manifest["tasks"] if row["suite"] == suite_name]
    for task in tasks:
        if task not in problems:
            raise ValueError(f"missing task: {task}")

    output.mkdir(parents=True)
    output.chmod(0o755)
    hashes = {}
    for task in tasks:
        problem = problems[task]
        name = f"humaneval-{int(task.split('/')[1])}"
        root = output / name
        root.mkdir()
        for folder in ("environment", "tests", "solution"):
            (root / folder).mkdir()
        for file in ("environment/Dockerfile", "tests/test.sh", "tests/score.py"):
            shutil.copyfile(TEMPLATES / file, root / file)
        config = (TEMPLATES / "task.toml").read_text()
        (root / "task.toml").write_text(
            config.format(name=name, version=suite["adapter_version"])
        )
        prompt = problem["prompt"].encode()
        (root / "instruction.md").write_bytes(
            (TEMPLATES / "instruction.md").read_bytes() + b"\n" + prompt
        )
        (root / "tests/prompt.txt").write_bytes(prompt)
        (root / "tests/test.txt").write_bytes(problem["test"].encode())
        (root / "tests/entry.txt").write_bytes(problem["entry_point"].encode())
        solution = problem["canonical_solution"].encode()
        (root / "solution/solve.sh").write_bytes(
            b"#!/bin/bash\nset -eu\ncat > /app/completion.py <<'END_SOLUTION'\n"
            + solution
            + b"\nEND_SOLUTION\ntruncate -s -1 /app/completion.py\n"
        )
        root.chmod(0o755)
        for path in root.rglob("*"):
            path.chmod(0o755 if path.is_dir() or path.suffix == ".sh" else 0o644)
        hashes[task] = {
            "revision": "sha256:" + Packager.compute_content_hash(root)[0],
            "source_sha256": tree_sha256(root),
            "verifier_sha256": tree_sha256(root / "tests"),
        }
    return hashes
