import json

import pytest
from host_plugin_acceptance import verify_trace

MARKER = "HOST-abcd1234"


def _step(name, output, **parameters):
    return {
        "event": "step_update",
        "step_update": {
            "state": "DONE",
            "tool_info": {"name": name, "parameters": parameters, "output": output},
        },
    }


def _command(command, result, code=0):
    return _step(
        "run_command",
        f"Command exited with code {code}.\n\nCommand output:\n{json.dumps(result)}\r\n",
        CommandLine=command,
    )


def _jsonl(events):
    return "\n".join(json.dumps(event) for event in events)


@pytest.mark.parametrize("backend", ["claude", "agy"])
def test_trace_requires_real_two_round_results_with_same_binding(backend):
    response = {
        "backend": backend,
        "session_id": "session-a",
        "workspace": "/test/work",
        "status": "completed",
        "exit_code": 0,
        "response": MARKER,
    }
    trace = [
        _step(
            "read_file",
            "16 lines, 2000 bytes",
            Path="/plugins/real/skills/dry-worker/SKILL.md",
        ),
        _command(
            "/test/dry-worker backends --json",
            [{"backend": backend, "available": True}],
        ),
        _command(
            f"printf '%s' {MARKER} | '/test/dry-worker' start --json",
            response | {"round": 1},
        ),
    ]
    narrative = {
        "event": "result",
        "result": {"status": "SUCCESS", "response": "Both succeeded."},
    }
    assert not verify_trace("agy", _jsonl(trace + [narrative]), MARKER)["passed"]
    failed_start = _command(
        f"printf '%s' {MARKER} | '/test/dry-worker' start --json",
        response | {"round": 1},
        code=1,
    )
    failure = verify_trace("agy", _jsonl(trace[:-1] + [failed_start]), MARKER)
    assert failure["start_command"] and failure["completed_rounds"] == 0
    wrong_workspace = _command(
        "printf follow-up | '/test/dry-worker' resume --json",
        response | {"round": None, "workspace": "/test/wrong"},
    )
    assert not verify_trace("agy", _jsonl(trace + [wrong_workspace]), MARKER)["passed"]
    resume = _command(
        "printf follow-up | '/test/dry-worker' resume --json",
        response | {"round": None},
    )
    completed = _jsonl(trace + [resume])
    assert verify_trace("agy", completed, MARKER, backend=backend)["passed"]
    assert not verify_trace("agy", completed, MARKER, backend="codex")["passed"]
