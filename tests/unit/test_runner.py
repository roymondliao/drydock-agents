import asyncio
import json
import signal
import sys
from dataclasses import replace
from functools import partial
from pathlib import Path

import pytest

from drydock_agents.adapters import BACKENDS
from drydock_agents.core import execution
from drydock_agents.core import runner as runner_module
from drydock_agents.core.adapter import Output, WorkerResult
from drydock_agents.core.errors import WorkerError, diagnostic
from drydock_agents.core.runner import Runner
from drydock_agents.core.schemas import ResumeRequest, StartRequest, Status, TaskResult
from drydock_agents.core.settings import Settings


@pytest.fixture
def runner(fixture_env):
    return Runner(Settings.load(), BACKENDS, "fixture")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("candidate", "native_code", "binding_matches", "result_code", "field"),
    [
        ({"answer": "unrelated", "artifacts": ["unverified"]}, None, True, None, None),
        ({"answer": "partial"}, None, True, "response_schema_invalid", "artifacts"),
        ("partial text", None, True, "response_schema_invalid", "response"),
        (
            {"answer": 1, "artifacts": []},
            None,
            True,
            "response_schema_invalid",
            "answer",
        ),
        (
            {"answer": "", "artifacts": [], "extra": 1},
            None,
            True,
            "response_schema_invalid",
            "extra",
        ),
        (None, "worker_failed", True, "worker_failed", None),
        (
            {"answer": "", "artifacts": []},
            None,
            False,
            "session_unavailable",
            "session_id",
        ),
    ],
)
async def test_runner_validates_final_candidate_only_after_native_outcome(
    runner,
    monkeypatch,
    candidate,
    native_code,
    binding_matches,
    result_code,
    field,
):
    monkeypatch.setenv("FIXTURE_SESSION_CONTINUATION", "1")
    initial = await runner.run(StartRequest(task="initial", backend="claude"))
    request = ResumeRequest(
        task="follow-up",
        backend="claude",
        session_id=initial.session_id,
        workspace=initial.workspace,
    )
    adapter = runner.discovery.backends["claude"].adapter
    launches = []

    async def process(command, prompt, *, on_exit):
        launches.append((command, json.loads(prompt)))
        output = Output(b"", b"", int(native_code is not None))
        on_exit(output)
        return output

    def parse(output, task):
        return WorkerResult(
            candidate_response=candidate,
            response="raw partial" if candidate is None else None,
            session_id=request.session_id
            if binding_matches
            else "11111111-2222-4333-8444-555555555555",
            error=diagnostic(native_code, detail="native API evidence")
            if native_code
            else None,
        )

    monkeypatch.setattr(adapter, "parse", parse)
    monkeypatch.setattr(runner_module, "run_process", process)
    result = await runner.run(request)
    assert [prompt for _, prompt in launches] == [{"task": "follow-up"}]
    assert result.workspace == request.workspace
    assert result.session_id == (request.session_id if binding_matches else None)
    assert result.exit_code == int(native_code is not None)
    if result_code is None:
        assert result.status == Status.COMPLETED
        assert result.structured_response.model_dump() == candidate
        assert result.response == candidate["answer"]
    else:
        assert result.status == Status.FAILED
        assert result.structured_response is None
        assert result.error.code == result_code
        assert result.error.field == field
        if native_code:
            assert result.error.detail == "native API evidence"
            assert result.response == "raw partial"


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ("success", "crash", "launch", "timeout", "cancel"))
async def test_codex_schema_file_lifetime(
    outcome, tmp_path, monkeypatch, wait_for_child, assert_reaped
):
    monkeypatch.setattr(
        execution,
        "NamedTemporaryFile",
        partial(execution.NamedTemporaryFile, dir=tmp_path),
    )
    adapter = BACKENDS["codex"].adapter
    assert adapter is not None
    task = TaskResult(
        backend="codex",
        executable=sys.executable,
        status=Status.RUNNING,
        effort="backend_default",
        web=False,
        timeout_s=900,
        host="fixture",
    )
    native, _ = adapter.command(task, tmp_path)
    stamp = tmp_path / "child.pid"
    script = """
import json, os, pathlib, sys, time
flag, filename, stdin_flag = sys.argv[1:]
assert flag == "--output-schema" and stdin_flag == "-"
path = pathlib.Path(filename)
assert path.stat().st_mode & 0o777 == 0o600
assert json.loads(path.read_text())["required"] == ["answer", "artifacts"]
pathlib.Path("child.pid").write_text(str(os.getpid()))
if os.environ["SCHEMA_TEST_OUTCOME"] == "crash":
    sys.exit(7)
if os.environ["SCHEMA_TEST_OUTCOME"] != "success":
    time.sleep(60)
"""
    monkeypatch.setenv("SCHEMA_TEST_OUTCOME", outcome)
    command = replace(
        native,
        argv=(str(tmp_path / "missing"),)
        if outcome == "launch"
        else (sys.executable, "-c", script, "-"),
    )
    if outcome == "launch":
        with pytest.raises(FileNotFoundError):
            await execution.run_process(command)
    elif outcome == "timeout":
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(5):
                await execution.run_process(command)
    elif outcome == "cancel":
        pending = asyncio.create_task(execution.run_process(command))
        try:
            await wait_for_child(stamp)
        finally:
            pending.cancel()
            with pytest.raises(asyncio.CancelledError):
                await pending
    else:
        result = await execution.run_process(command)
        assert result.returncode == (7 if outcome == "crash" else 0), result.stderr
    if outcome != "launch":
        assert_reaped(await wait_for_child(stamp))
    assert list(tmp_path.glob("*.json")) == []


@pytest.mark.asyncio
async def test_timeout_signal_and_no_records(
    runner,
    monkeypatch,
    wait_for_child,
    assert_reaped,
):
    monkeypatch.setenv("FIXTURE_CHILD", "1")
    monkeypatch.setattr(execution, "TERMINATION_GRACE", 0.1)
    request = StartRequest(task="fixture", backend="claude").model_copy(
        update={"timeout_s": 2}
    )
    result = await runner.run(request)
    assert result.workspace is not None
    pid = await wait_for_child(Path(result.workspace) / "child.pid")
    assert result.status == Status.TIMED_OUT
    assert result.elapsed_s >= 2
    assert result.exit_code is None and result.exit_signal == signal.SIGKILL
    assert result.workspace is not None
    assert {path.name for path in Path(result.workspace).iterdir()} == {
        "received.txt",
        "child.pid",
    }
    assert_reaped(pid)


@pytest.mark.asyncio
async def test_timeout_covers_work_preparation_and_result_parsing(runner, monkeypatch):
    import time

    prepare = runner_module.create_workspace

    def slow_workspace(*args):
        time.sleep(1.1)
        return prepare(*args)

    monkeypatch.setattr(runner_module, "create_workspace", slow_workspace)
    request = StartRequest(task="fixture", backend="claude").model_copy(
        update={"timeout_s": 1}
    )
    result = await runner.run(request)
    assert result.status == Status.TIMED_OUT
    assert list(Path(result.workspace).iterdir()) == []
    assert result.exit_code is None and result.exit_signal is None
    monkeypatch.setattr(runner_module, "create_workspace", prepare)

    adapter = runner.discovery.backends["claude"].adapter
    assert adapter is not None
    parse = adapter.parse

    def slow_parse(*args):
        time.sleep(2.1)
        return parse(*args)

    monkeypatch.setattr(adapter, "parse", slow_parse)
    request = request.model_copy(update={"timeout_s": 2})
    result = await runner.run(request)
    assert result.status == Status.TIMED_OUT
    assert result.response.startswith("第一段")
    assert result.exit_code == 0 and result.exit_signal is None
    assert Path(result.workspace, "received.txt").exists()


@pytest.mark.asyncio
async def test_cancellation_reaps_group_and_releases_worker_slot(
    runner, monkeypatch, wait_for_child, assert_reaped
):
    runner.settings.max_workers = 1
    monkeypatch.setenv("FIXTURE_CHILD", "1")
    monkeypatch.setattr(execution, "TERMINATION_GRACE", 0.1)
    request = StartRequest(task="fixture", backend="claude")
    worker = asyncio.create_task(runner.run(request))
    try:
        async with asyncio.timeout(5):
            while not (
                paths := list(runner.settings.workspace_root.glob("*/child.pid"))
            ):
                await asyncio.sleep(0.02)
        pid = await wait_for_child(paths[0])
        with pytest.raises(WorkerError) as rejected:
            await runner.run(request)
        assert rejected.value.error.code == "worker_limit"
    finally:
        worker.cancel()
        with pytest.raises(asyncio.CancelledError):
            await worker
    assert_reaped(pid)
    monkeypatch.delenv("FIXTURE_CHILD")
    assert (await runner.run(request)).status == Status.COMPLETED
