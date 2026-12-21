"""Synthetic CLI for smoke.py and offline fixture runs. No model, network or real user profile."""

import json
import os
import sys
from pathlib import Path
from uuid import uuid4

if sys.argv[1:] == ["--version"]:
    print("2.1.348 (fixture)")
    sys.exit()

root = Path(os.environ["FIXTURE_ACCOUNT_HOME"])
assert "fixture-model" in sys.argv

if "--add-dir" in sys.argv:
    task = Path(sys.argv[sys.argv.index("--add-dir") + 1])
    assert task == root / "task" and Path.cwd().parent == root / "workspaces"
    assert Path(os.environ["CLAUDE_CONFIG_DIR"]) == root / ".drydock-agents/claude"
    assert "--safe-mode" in sys.argv
    payload = json.load(sys.stdin)
    assert str(task) in payload["context"]
    instruction = payload["task"]
else:
    task = Path.cwd()
    assert task == root / "task"
    assert "-p" in sys.argv and "--output-format" in sys.argv
    assert os.environ.get("CLAUDE_CONFIG_DIR") != str(root / ".drydock-agents/claude")
    instruction = sys.stdin.read()

(task / "result.json").write_text(json.dumps(instruction))
print(
    json.dumps(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "session_id": str(uuid4()),
            "result": "ok",
            "structured_output": {"answer": "ok", "artifacts": []},
            "usage": {
                "input_tokens": 11,
                "cache_creation_input_tokens": 2,
                "cache_read_input_tokens": 3,
                "output_tokens": 7,
            },
        }
    )
)
