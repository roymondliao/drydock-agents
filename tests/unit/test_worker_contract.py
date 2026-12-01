import json

import pytest
from pydantic import ValidationError

from drydock_agents.core.runner import Runner
from drydock_agents.core.schemas import (
    StartRequest,
    Status,
    TaskResult,
    WorkerRequest,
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
        model="fixture",
    )
    assert json.loads(request.message()) == {
        "task": task,
        "context": "@missing.txt",
        "requirements": [" first ", "second"],
    }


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
