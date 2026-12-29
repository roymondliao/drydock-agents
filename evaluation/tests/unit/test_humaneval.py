import asyncio
from contextlib import nullcontext
import gzip
import hashlib
import json
import runpy
import subprocess
from unittest.mock import AsyncMock, Mock

import pytest

from adapters.humaneval.adapter import convert
from drydock_eval import terminal
from drydock_eval.images import runtime_tag
from drydock_eval.manifest import load_manifest

PROBLEM = {
    "task_id": "HumanEval/0",
    "prompt": "def f():\n    # '\"\\\n",
    "canonical_solution": "    return 'a\\\\b'\n",
    "test": "\n\ndef check(candidate):\n    assert candidate() == 'a\\\\b'\n",
    "entry_point": "f",
}


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "data.gz"
    path.write_bytes(gzip.compress(json.dumps(PROBLEM).encode() + b"\n"))
    manifest = load_manifest()
    manifest["tasks"] = manifest["tasks"][-5:-4]
    manifest["suites"]["humaneval"]["sha256"] = hashlib.sha256(
        path.read_bytes()
    ).hexdigest()
    return path, manifest


@pytest.fixture
def task(tmp_path, source):
    path, manifest = source
    convert(path, tmp_path / "tasks", manifest)
    return tmp_path / "tasks/humaneval-0"


def test_convert(source, tmp_path):
    path, manifest = source
    root = tmp_path / "first"
    hashes = convert(path, root, manifest)
    assert hashes == convert(path, tmp_path / "second", manifest)
    assert list(hashes) == ["HumanEval/0"]
    task = root / "humaneval-0"
    for item in task.rglob("*"):
        mode = 0o755 if item.is_dir() or item.suffix == ".sh" else 0o644
        assert item.stat().st_mode & 0o777 == mode
    instruction = (task / "instruction.md").read_bytes()
    assert instruction.endswith(PROBLEM["prompt"].encode())
    assert PROBLEM["test"].encode() not in instruction
    assert PROBLEM["canonical_solution"].encode() not in instruction
    assert (task / "tests/prompt.txt").read_bytes() == PROBLEM["prompt"].encode()
    assert (task / "tests/test.txt").read_bytes() == PROBLEM["test"].encode()
    oracle = (task / "solution/solve.sh").read_bytes()
    assert PROBLEM["canonical_solution"].encode() in oracle
    with pytest.raises(FileExistsError):
        convert(path, root, manifest)
    manifest["tasks"][0]["task"] = "HumanEval/999"
    with pytest.raises(ValueError, match="missing task"):
        convert(path, tmp_path / "missing", manifest)
    path.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="SHA-256"):
        convert(path, tmp_path / "invalid", manifest)


@pytest.mark.parametrize(
    ("answer", "reward"),
    [
        (PROBLEM["canonical_solution"].encode(), 1),
        (b"    return None", 0),
        (b"    return (", 0),
        (b"```python\n    return None\n```", 0),
        (b"    import sys; sys.exit(0)", 0),
        (b"    import os; os._exit(0)", 0),
        (b"    while True: pass", 0),
        (b"\xff", 0),
        (None, 0),
    ],
)
def test_score(task, answer, reward, monkeypatch):
    score = runpy.run_path(str(task / "tests/score.py"))["score"]
    completion = task / "completion.py"
    if answer is not None:
        completion.write_bytes(answer)
    if answer == b"    while True: pass":
        run = subprocess.run

        def short_timeout(*args, **kwargs):
            assert kwargs["timeout"] == 10
            kwargs["timeout"] = 0.2
            return run(*args, **kwargs)

        monkeypatch.setattr(subprocess, "run", short_timeout)
    assert score(completion) == reward


def test_invalid_files_and_broken_scorer(task):
    score = runpy.run_path(str(task / "tests/score.py"))["score"]
    assert score(task) == 0
    valid = task / "valid"
    valid.write_bytes(PROBLEM["canonical_solution"].encode())
    link = task / "link"
    link.symlink_to(valid)
    assert score(link) == 0
    large = task / "large"
    large.write_bytes(valid.read_bytes() + b" " * 2**20)
    assert score(large) == 0
    (task / "tests/test.txt").unlink()
    with pytest.raises(FileNotFoundError):
        score(valid)


def test_smoke_platform(task, monkeypatch):
    preflight = Mock(return_value=("image", "runtime"))
    monkeypatch.setattr(terminal, "exclusive", lambda peak: nullcontext())
    monkeypatch.setattr(terminal, "preflight", preflight)
    monkeypatch.setattr(terminal, "check_tools", Mock())
    execute = AsyncMock(side_effect=[{"container_id": "a"}, {"container_id": "b"}])
    monkeypatch.setattr(terminal, "execute", execute)
    asyncio.run(terminal.smoke(task, "HumanEval/0", "claude", None))
    assert preflight.call_args.args[2] == runtime_tag("linux/arm64")
    assert execute.await_count == 2
