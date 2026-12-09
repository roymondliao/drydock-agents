import json

import pytest
from pydantic import ValidationError

from drydock_agents.core.errors import diagnostic, validation_error
from drydock_agents.core.runner import Runner
from drydock_agents.core.schemas import (
    BrowserTestAttempt,
    BrowserTestResult,
    StartRequest,
    Status,
    TaskResult,
    Usage,
    UsageCounts,
    WorkerRequest,
    WorkerResponse,
    WorkspaceAccess,
    response_schema,
)


def test_worker_message_keeps_only_round_input():
    task = '  Python 🌱\r\n```py\nprint("x")\n```\n'
    assert json.loads(WorkerRequest(task=task).message()) == {"task": task}
    request = StartRequest(
        task=task,
        context="@missing.txt",
        requirements=[" first ", "second"],
        backend="claude",
        web=True,
        browser=True,
        model="fixture",
        workspace_access=WorkspaceAccess(
            worktree="/project checkout", test_argv=["pnpm run test:e2e"]
        ),
    )
    assert json.loads(request.message()) == {
        "task": task,
        "context": "@missing.txt",
        "requirements": [" first ", "second"],
    }


def test_browser_result_serializes_independently_of_worker_exit():
    result = TaskResult(
        backend="claude",
        executable="fixture",
        effort="backend_default",
        status=Status.RUNNING,
        web=False,
        timeout_s=900,
        host="fixture",
        browser_test=BrowserTestResult(),
    )
    assert result.result().model_dump(mode="json")["browser_test"] == {
        "status": "not_run",
        "attempts": [],
    }

    result.browser_test = BrowserTestResult(
        status="cancelled",
        attempts=[
            BrowserTestAttempt(number=1, status="failed", exit_code=1, log_path="/log"),
            BrowserTestAttempt(number=2, status="cancelled", artifacts=["/trace.zip"]),
        ],
    )
    result.exit_code = 0
    payload = json.loads(result.result().model_dump_json())
    assert payload["metadata"]["exit_code"] == 0
    assert payload["browser_test"] == {
        "status": "cancelled",
        "attempts": [
            {
                "number": 1,
                "status": "failed",
                "exit_code": 1,
                "log_path": "/log",
                "artifacts": [],
            },
            {
                "number": 2,
                "status": "cancelled",
                "exit_code": None,
                "log_path": None,
                "artifacts": ["/trace.zip"],
            },
        ],
    }


@pytest.mark.parametrize(
    ("access", "field"),
    [
        ({}, "worktree"),
        ({"worktree": "relative"}, "worktree"),
        ({"worktree": "/bad\0path"}, "worktree"),
        ({"worktree": 123}, "worktree"),
        ({"worktree": "/repo", "temp_dir": "relative"}, "temp_dir"),
        ({"worktree": "/repo", "runtime_dirs": "/runtime"}, "runtime_dirs"),
        ({"worktree": "/repo", "runtime_dirs": ["/ok", 7]}, "runtime_dirs[1]"),
        ({"worktree": "/repo", "test_argv": "pytest"}, "test_argv"),
        ({"worktree": "/repo", "test_argv": []}, "test_argv"),
        ({"worktree": "/repo", "test_argv": [" "]}, "test_argv"),
        ({"worktree": "/repo", "test_argv": ["pytest", "bad\0arg"]}, "test_argv[1]"),
        ({"worktree": "/repo", "extra": True}, "extra"),
    ],
)
def test_workspace_access_validation_reports_nested_field(access, field):
    with pytest.raises(ValidationError) as rejected:
        StartRequest(backend="claude", task="ok", workspace_access=access)
    error = validation_error(rejected.value).error
    assert error.code == "invalid_input"
    assert error.field == f"workspace_access.{field}"


@pytest.mark.parametrize(
    "values",
    [
        {},
        {"task": 5},
        {"task": " "},
        {"task": "ok", "requirements": ["\t"]},
        {"task": "ok", "schema": {}},
    ],
)
def test_worker_request_rejects_invalid_fields(values):
    with pytest.raises(ValidationError):
        WorkerRequest.model_validate(values)


@pytest.mark.parametrize(
    ("candidate", "field"),
    [
        ({"answer": "unrelated but valid", "artifacts": ["../../missing"]}, None),
        ('{"answer":"full 🌱\n","artifacts":[]}'.replace("\n", "\\n"), None),
        ('```json\n{"answer":"x","artifacts":[]}\n```', "response"),
        ("ordinary text", "response"),
        ('{"answer":', "response"),
        ({"answer": "missing"}, "artifacts"),
        ({"answer": "x", "artifacts": [7]}, "artifacts[0]"),
        ({"answer": 7, "artifacts": []}, "answer"),
        ({"answer": "\ud800", "artifacts": []}, "answer"),
        ({"answer": "x", "artifacts": [], "status": "completed"}, "status"),
    ],
)
def test_fixed_response_schema_validates_shape_only(candidate, field):
    schema = json.loads(response_schema())
    assert schema["additionalProperties"] is False
    assert schema["required"] == ["answer", "artifacts"]
    task = TaskResult(
        backend="claude",
        executable="fixture",
        effort="backend_default",
        status=Status.RUNNING,
        web=False,
        timeout_s=900,
        host="fixture",
    )
    Runner._validate_response(task, candidate)
    if field is None:
        assert task.error is None
        assert task.structured_response is not None
        assert task.response == task.structured_response.answer
    else:
        assert task.structured_response is None
        assert task.error is not None
        assert (
            task.error.code == "response_schema_invalid" and task.error.field == field
        )
        assert task.response is not None
        task.response.encode("utf-8")


def test_task_result_converts_completed_record_to_grouped_result():
    task = TaskResult(
        status=Status.COMPLETED,
        backend="codex",
        executable="/usr/local/bin/codex",
        version="0.174.0",
        model="requested-model",
        reported_model="reported-model",
        effort="high",
        web=True,
        timeout_s=1200,
        host="mcp",
        workspace="/workspaces/round-1",
        config_dir="/profiles/codex",
        session_id="01a220a1-015e-79e1-a074-359fc76acf21",
        permissions={"policy": "native", "web": True},
        elapsed_s=12.5,
        exit_code=0,
        exit_signal=None,
        usage=Usage(
            session=UsageCounts(
                input_tokens=32736,
                cached_input_tokens=21504,
                output_tokens=88,
            )
        ),
        response="done",
        structured_response=WorkerResponse(answer="done", artifacts=["report.md"]),
    )
    payload = task.result().model_dump(mode="json")
    assert payload == {
        "status": "completed",
        "response": {"answer": "done", "artifacts": ["report.md"]},
        "error": None,
        "warnings": [],
        "backend": "codex",
        "session_id": "01a220a1-015e-79e1-a074-359fc76acf21",
        "workspace": "/workspaces/round-1",
        "request": {
            "model": "requested-model",
            "effort": "high",
            "timeout_s": 1200,
            "permissions": {"policy": "native", "web": True},
        },
        "metadata": {
            "host": "mcp",
            "executable": "/usr/local/bin/codex",
            "version": "0.174.0",
            "config_dir": "/profiles/codex",
            "model": "reported-model",
            "elapsed_s": 12.5,
            "exit_code": 0,
            "exit_signal": None,
            "usage": {
                "round": None,
                "session": {
                    "input_tokens": 32736,
                    "cached_input_tokens": 21504,
                    "output_tokens": 88,
                },
            },
        },
    }


@pytest.mark.parametrize(
    ("raw_response", "detail", "expected_raw_output"),
    [
        ("partial text", "native error", "partial text"),
        ("partial text\n", None, "partial text\n"),
        ("native error\n", "native error", None),
        ("   \n\t ", "native error", None),
        (None, "native error", None),
    ],
)
def test_task_result_error_raw_output_and_warnings(
    raw_response, detail, expected_raw_output
):
    error = diagnostic("worker_failed", detail=detail, backend="codex")
    warning = diagnostic(
        "worker_warning",
        backend="codex",
        severity="warning",
        detail="native warning",
    )
    task = TaskResult(
        status=Status.FAILED,
        backend="codex",
        executable="/usr/local/bin/codex",
        effort="backend_default",
        web=False,
        timeout_s=900,
        host="cli",
        response=raw_response,
        error=error,
        warnings=[warning],
    )
    payload = task.result().model_dump(mode="json")
    assert payload["response"] is None
    assert payload["error"] == {
        **error.model_dump(mode="json"),
        "raw_output": expected_raw_output,
    }
    assert payload["warnings"] == [warning.model_dump(mode="json")]
    assert "raw_output" not in payload["warnings"][0]
