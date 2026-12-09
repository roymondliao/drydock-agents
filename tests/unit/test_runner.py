import asyncio
import json
import os
import signal
import sys
from dataclasses import replace
from functools import partial
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from drydock_agents.adapters import BACKENDS
from drydock_agents.core import execution
from drydock_agents.core import runner as runner_module
from drydock_agents.core.adapter import Output, WorkerResult
from drydock_agents.core.errors import WorkerError, diagnostic
from drydock_agents.core.runner import Runner
from drydock_agents.core.schemas import (
    ResumeRequest,
    StartRequest,
    Status,
    TaskResult,
    WorkspaceAccess,
)
from drydock_agents.core.settings import Settings


@pytest.fixture
def runner(fixture_env):
    return Runner(Settings.load(), BACKENDS, "fixture")


@pytest.mark.asyncio
async def test_backend_selected_precedes_preparation_on_each_round(runner, monkeypatch):
    notifications = []
    prepare = runner_module.select_profile

    def select_profile(result, **options):
        notifications.append(result.status)
        return prepare(result, **options)

    async def report(backend):
        notifications.append(backend)
        raise RuntimeError("progress sink unavailable")

    monkeypatch.setattr(runner_module, "select_profile", select_profile)
    monkeypatch.setenv("FIXTURE_SESSION_CONTINUATION", "1")
    start = await runner.run(
        StartRequest(backend="claude", task="initial"), on_backend_selected=report
    )
    assert start.status == Status.COMPLETED
    resume = ResumeRequest.model_validate(
        {
            "backend": start.backend,
            "session_id": start.session_id,
            "workspace": start.workspace,
            "task": "follow-up",
        }
    )
    result = await runner.run(resume, on_backend_selected=report)
    assert result.status == Status.COMPLETED
    assert (result.backend, result.workspace, result.session_id) == (
        start.backend,
        start.workspace,
        start.session_id,
    )
    assert notifications == ["claude", Status.PREPARING, "claude", Status.PREPARING]


@pytest.mark.asyncio
async def test_backend_callback_cancel_and_preparation_rejections(runner):
    runner.settings.max_workers = 1
    reporting = asyncio.Event()
    calls = []

    async def report(backend):
        calls.append(backend)
        reporting.set()
        await asyncio.Future()

    request = StartRequest(backend="claude", task="fixture")
    for backend in ("unknown", "codex"):
        with pytest.raises(WorkerError) as rejected:
            await runner.run(
                StartRequest(backend=backend, task="fixture"),
                on_backend_selected=report,
            )
        assert rejected.value.error.code == "backend_unavailable"
    with pytest.raises(WorkerError) as defaults:
        await runner.run(
            request,
            defaults=WorkerError(
                diagnostic(
                    "configuration_invalid",
                    reason="invalid saved model",
                    setting="backends.claude.model",
                    path="config.toml",
                )
            ),
            on_backend_selected=report,
        )
    assert defaults.value.error.code == "configuration_invalid"
    assert not calls

    pending = asyncio.create_task(runner.run(request, on_backend_selected=report))
    try:
        async with asyncio.timeout(5):
            await reporting.wait()
        with pytest.raises(WorkerError) as limit:
            await runner.run(request, on_backend_selected=report)
        assert limit.value.error.code == "worker_limit"
    finally:
        await runner.shutdown()
        with pytest.raises(asyncio.CancelledError):
            await pending
    with pytest.raises(WorkerError) as closing:
        await runner.run(request, on_backend_selected=report)
    assert closing.value.error.code == "runner_closing"
    assert calls == ["claude"]
    assert not runner.settings.workspace_root.exists()


@pytest.mark.asyncio
async def test_reaped_process_keeps_exit_code_when_group_access_is_revoked(monkeypatch):
    process = Mock(spec=asyncio.subprocess.Process, pid=123, returncode=0)
    process.wait = AsyncMock(return_value=0)
    monkeypatch.setattr(
        execution, "_signal_group", Mock(side_effect=[True, PermissionError()])
    )
    assert await execution._reap_group(process) == 0


@pytest.mark.asyncio
async def test_group_access_revoked_before_exit_notification(monkeypatch):
    process = Mock(spec=asyncio.subprocess.Process, pid=123, returncode=None)
    process.wait = AsyncMock(return_value=0)
    monkeypatch.setattr(execution, "_signal_group", Mock(side_effect=PermissionError()))
    asyncio.get_running_loop().call_soon(setattr, process, "returncode", 0)
    assert await execution._reap_group(process) == 0
    process.wait.assert_awaited_once()


@pytest.mark.asyncio
async def test_live_group_permission_failure_is_preserved(monkeypatch):
    process = Mock(spec=asyncio.subprocess.Process, pid=123, returncode=None)
    process.wait = AsyncMock()
    denied = PermissionError("cannot signal a live group")
    monkeypatch.setattr(execution, "_signal_group", Mock(side_effect=denied))
    monkeypatch.setattr(execution, "TERMINATION_GRACE", 0.01)
    with pytest.raises(PermissionError) as error:
        await execution._reap_group(process)
    assert error.value is denied
    process.wait.assert_not_awaited()


@pytest.mark.asyncio
async def test_invalid_workspace_directories_reject_before_preparation(
    runner, tmp_path
):
    regular_file = tmp_path / "file"
    regular_file.touch()
    cases = [
        ({"worktree": str(tmp_path / "missing")}, "worktree"),
        ({"temp_dir": str(regular_file)}, "temp_dir"),
        ({"runtime_dirs": [str(tmp_path), str(regular_file)]}, "runtime_dirs[1]"),
    ]
    for options, field in cases:
        request = StartRequest(
            backend="claude",
            task="never dispatched",
            workspace_access=WorkspaceAccess.model_validate(
                {"worktree": str(tmp_path), **options}
            ),
        )
        result = await runner.run(request)
        assert result.status == Status.FAILED
        assert result.error.code == "invalid_input"
        assert result.error.field == f"workspace_access.{field}"
        assert result.exit_code is None
    assert not runner.settings.workspace_root.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("backend", "field"),
    (
        ("claude", "workspace_access.worktree"),
        ("codex", "workspace_access"),
        ("agy", "workspace_access.runtime_dirs"),
    ),
)
async def test_unsupported_workspace_access_rejects_before_launch(
    runner, tmp_path, backend, field
):
    executable = tmp_path / "bin" / backend
    if backend != "claude":
        executable.symlink_to(tmp_path / "bin" / "claude")
    worktree = tmp_path / "project*"
    worktree.mkdir()
    result = await runner.run(
        StartRequest(
            backend=backend,
            task="never dispatched",
            workspace_access=WorkspaceAccess(
                worktree=str(worktree), runtime_dirs=[str(tmp_path)]
            ),
        )
    )
    assert result.status == Status.FAILED
    assert result.error.code == "workspace_access_unsupported"
    assert result.error.backend == backend
    assert result.error.field == field
    assert result.exit_code is None and result.permissions is None
    assert list(Path(result.workspace).iterdir()) == []


@pytest.mark.asyncio
async def test_workspace_access_is_isolated_per_round(runner, tmp_path, monkeypatch):
    monkeypatch.setenv("FIXTURE_SESSION_CONTINUATION", "1")
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    initial = await runner.run(StartRequest(task="initial", backend="claude"))
    binding = {"session_id": initial.session_id, "workspace": initial.workspace}
    worktrees, temps, runtimes = [
        [tmp_path / f"{kind} {round_name}" for round_name in ("A", "B")]
        for kind in ("worktree", "temp", "runtime")
    ]
    for directory in worktrees + temps + runtimes:
        directory.mkdir()
    worktree_link = tmp_path / "checkout link"
    worktree_link.symlink_to(worktrees[0], target_is_directory=True)
    runtime_link = tmp_path / "runtime link"
    runtime_link.symlink_to(runtimes[1], target_is_directory=True)
    adapter = runner.discovery.backends["claude"].adapter
    original_prepare = adapter.prepare_command
    prepared = {}
    launched = {}
    barrier = asyncio.Barrier(2)

    async def prepare(task, cwd, *, session_id, workspace_access):
        prepared[str(cwd)] = (session_id, workspace_access)
        return await original_prepare(task, cwd, session_id=session_id)

    async def process(command, prompt, *, on_exit):
        message = json.loads(prompt)
        launched[message["task"]] = (command, message)
        if message["task"] in ("A", "B"):
            await barrier.wait()
        output = Output(b"", b"", 0)
        on_exit(output)
        return output

    monkeypatch.setattr(adapter, "prepare_command", prepare)
    monkeypatch.setattr(runner_module, "run_process", process)
    monkeypatch.setattr(
        adapter,
        "parse",
        lambda *_, **__: WorkerResult(
            session_id=initial.session_id,
            candidate_response={"answer": "ok", "artifacts": []},
        ),
    )
    requests = [
        StartRequest(
            task="A",
            backend="claude",
            workspace_access=WorkspaceAccess(
                worktree=str(worktree_link),
                temp_dir=str(temps[0]),
                runtime_dirs=[str(runtime_link), str(runtimes[0]), str(runtimes[1])],
                test_argv=["pytest", ""],
            ),
        ),
        ResumeRequest(
            task="B",
            backend="claude",
            **binding,
            workspace_access=WorkspaceAccess(
                worktree=str(worktrees[1]), temp_dir=str(temps[1])
            ),
        ),
    ]
    async with asyncio.timeout(5):
        results = await asyncio.gather(*(runner.run(request) for request in requests))
    for index, (request, result) in enumerate(zip(requests, results, strict=True)):
        command, prompt = launched[request.task]
        session_id, access = prepared[result.workspace]
        assert result.status == Status.COMPLETED
        assert result.session_id == initial.session_id
        assert session_id == getattr(request, "session_id", None)
        assert command.cwd == Path(result.workspace)
        assert command.cwd != worktrees[index].resolve()
        assert prompt == {"task": request.task}
        assert access.worktree == str(worktrees[index].resolve())
        assert (
            command.env_overrides["TMPDIR"]
            == access.temp_dir
            == str(temps[index].resolve())
        )
        assert command.env_overrides["CLAUDE_CONFIG_DIR"] == result.config_dir
        assert access.runtime_dirs == (
            [str(path.resolve()) for path in reversed(runtimes)] if index == 0 else []
        )
        assert access.test_argv == (["pytest", ""] if index == 0 else None)
        assert result.permissions["workspace_access"] == {
            "worktree": access.worktree,
            "temp_dir": access.temp_dir,
            "runtime_dirs": access.runtime_dirs,
            "test_argv_requested": index == 0,
        }
    assert results[1].workspace == initial.workspace
    baseline = await runner.run(
        ResumeRequest(task="baseline", backend="claude", **binding)
    )
    assert baseline.status == Status.COMPLETED
    assert baseline.workspace == initial.workspace
    assert prepared[baseline.workspace] == (initial.session_id, None)
    assert "workspace_access" not in baseline.permissions
    assert "TMPDIR" not in launched["baseline"][0].env_overrides
    assert os.environ["TMPDIR"] == str(tmp_path)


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

    def parse(output, task, *, resume=False):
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

    def slow_parse(*args, **kwargs):
        time.sleep(2.1)
        return parse(*args, **kwargs)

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


@pytest.mark.asyncio
async def test_runner_keeps_requested_and_reported_model_separate(runner, monkeypatch):
    adapter = runner.discovery.backends["claude"].adapter
    session_id = "7bd743e7-c4a3-425c-9d0d-87cf5f6737a0"

    async def process(command, prompt, *, on_exit):
        output = Output(b"", b"", 0)
        on_exit(output)
        return output

    monkeypatch.setattr(runner_module, "run_process", process)
    monkeypatch.setattr(
        adapter,
        "parse",
        lambda *_, **__: WorkerResult(
            session_id=session_id,
            model="reported-model",
            candidate_response={"answer": "ok", "artifacts": []},
        ),
    )
    task = await runner.run(
        StartRequest(task="check model", backend="claude", model="requested-model")
    )
    assert task.model == "requested-model"
    assert task.reported_model == "reported-model"
    grouped = task.result()
    assert grouped.request.model == "requested-model"
    assert grouped.metadata.model == "reported-model"


@pytest.mark.asyncio
async def test_runner_redacts_warnings_and_preserves_answer_and_session(
    runner, monkeypatch
):
    from drydock_agents.core.errors import tool_denied_warning

    adapter = runner.discovery.backends["claude"].adapter
    session_id = "7bd743e7-c4a3-425c-9d0d-87cf5f6737a0"
    sample = 'client --password "EXAMPLE TWO" --max-tokens 100'

    async def process(command, prompt, *, on_exit):
        output = Output(b"", b"", 0)
        on_exit(output)
        return output

    monkeypatch.setattr(runner_module, "run_process", process)
    monkeypatch.setattr(
        adapter,
        "parse",
        lambda *_, **__: WorkerResult(
            session_id=session_id,
            warnings=(tool_denied_warning("claude", "Bash", sample),),
            candidate_response={"answer": sample, "artifacts": []},
        ),
    )
    started = await runner.run(StartRequest(task="handoff", backend="claude"))
    assert started.status == Status.COMPLETED
    grouped = started.result()
    assert grouped.warnings[0].detail == "client --password [redacted] --max-tokens 100"
    assert grouped.response is not None
    assert grouped.response.answer == sample
    assert grouped.session_id == session_id

    resumed = await runner.run(
        ResumeRequest.model_validate(
            {
                "backend": "claude",
                "session_id": grouped.session_id,
                "workspace": grouped.workspace,
                "task": "follow-up",
            }
        )
    )
    assert resumed.status == Status.COMPLETED
    assert resumed.session_id == session_id


@pytest.mark.asyncio
async def test_runner_redacts_failed_error_warnings_raw_output_and_timeout(
    runner, monkeypatch
):
    from drydock_agents.core.errors import sandbox_failure_warning, tool_denied_warning

    adapter = runner.discovery.backends["claude"].adapter
    session_id = "7bd743e7-c4a3-425c-9d0d-87cf5f6737a0"

    async def process(command, prompt, *, on_exit):
        output = Output(b"", b"", 1)
        on_exit(output)
        return output

    monkeypatch.setattr(runner_module, "run_process", process)

    raw_response = (
        "Partial answer with api_key=keep-in-partial\n"
        "Authorization: Bearer EXAMPLE_HEADER\n"
    )
    monkeypatch.setattr(
        adapter,
        "parse",
        lambda *_, **__: WorkerResult(
            session_id=session_id,
            response=raw_response,
            error=diagnostic(
                "worker_failed",
                detail="SERVICE_TOKEN=EXAMPLE_ERR https://demo:EXAMPLE_PASS@svc.test/a?page=2&access_token=EXAMPLE_Q",
            ),
            warnings=(
                tool_denied_warning("claude", "Bash", "curl -u demo:EXAMPLE_W1"),
                sandbox_failure_warning("claude", "Bash", "MYTOKEN=EXAMPLE_W2 cmd"),
            ),
        ),
    )
    failed = await runner.run(StartRequest(task="fail-multi", backend="claude"))
    grouped = failed.result()
    assert grouped.error is not None
    assert grouped.error.detail == (
        "SERVICE_TOKEN=[redacted] https://[redacted]@svc.test/a?page=2&access_token=[redacted]"
    )
    assert [warning.detail for warning in grouped.warnings] == [
        "curl -u [redacted]",
        "MYTOKEN=[redacted] cmd",
    ]
    assert grouped.error.raw_output == (
        "Partial answer with api_key=keep-in-partial\nAuthorization: [redacted]\n"
    )

    dedup_detail = "Authorization: Bearer EXAMPLE_DUP"
    monkeypatch.setattr(
        adapter,
        "parse",
        lambda *_, **__: WorkerResult(
            response="Authorization: Bearer EXAMPLE_DUP",
            error=diagnostic("worker_failed", detail=dedup_detail),
        ),
    )
    deduped = await runner.run(StartRequest(task="dedup", backend="claude"))
    assert deduped.result().error is not None
    assert deduped.result().error.detail == "Authorization: [redacted]"
    assert deduped.result().error.raw_output is None

    flag_detail = 'client --password "EXAMPLE TWO" --max-tokens 100'
    redacted_flag_detail = "client --password [redacted] --max-tokens 100"
    redact_calls: list[str] = []
    original_redact = runner_module.redact_native_detail

    def counting_redact(text: str) -> str:
        redact_calls.append(text)
        return original_redact(text)

    monkeypatch.setattr(runner_module, "redact_native_detail", counting_redact)
    monkeypatch.setattr(
        adapter,
        "parse",
        lambda *_, **__: WorkerResult(
            response=f"{flag_detail}\n",
            error=diagnostic("worker_failed", detail=flag_detail),
        ),
    )
    flag_deduped = await runner.run(StartRequest(task="dedup-flag", backend="claude"))
    assert flag_deduped.result().error is not None
    assert flag_deduped.result().error.detail == redacted_flag_detail
    assert flag_deduped.result().error.raw_output is None
    assert redact_calls == [flag_detail]

    redact_calls.clear()
    padded_detail = f"  {flag_detail}\n"
    monkeypatch.setattr(
        adapter,
        "parse",
        lambda *_, **__: WorkerResult(
            response=(
                f'Partial answer with --password "KEEP ME"\n'
                f"{padded_detail}"
                f"Echoed again: {flag_detail}\n"
            ),
            error=diagnostic("worker_failed", detail=padded_detail),
        ),
    )
    partial_with_echo = await runner.run(
        StartRequest(task="partial-with-echo", backend="claude")
    )
    assert partial_with_echo.result().error is not None
    assert partial_with_echo.result().error.detail == f"  {redacted_flag_detail}\n"
    assert partial_with_echo.result().error.raw_output == (
        f'Partial answer with --password "KEEP ME"\n'
        f"  {redacted_flag_detail}\n"
        f"Echoed again: {redacted_flag_detail}\n"
    )
    assert redact_calls == [padded_detail]

    redact_calls.clear()
    monkeypatch.setattr(
        adapter,
        "parse",
        lambda *_, **__: WorkerResult(
            response='Unrelated partial answer with --password "KEEP ME"\n',
            error=diagnostic("worker_failed", detail=flag_detail),
        ),
    )
    distinct_partial = await runner.run(
        StartRequest(task="distinct-flag", backend="claude")
    )
    assert distinct_partial.result().error is not None
    assert distinct_partial.result().error.detail == redacted_flag_detail
    assert (
        distinct_partial.result().error.raw_output
        == 'Unrelated partial answer with --password "KEEP ME"\n'
    )
    assert redact_calls == [flag_detail]
    monkeypatch.setattr(runner_module, "redact_native_detail", original_redact)

    async def timed_out_process(command, prompt, *, on_exit):
        on_exit(Output(b"", b"", 0))
        raise TimeoutError

    monkeypatch.setattr(runner_module, "run_process", timed_out_process)
    monkeypatch.setattr(
        adapter,
        "parse",
        lambda *_, **__: WorkerResult(
            response="Partial before timeout\nAuthorization: Bearer EXAMPLE_TIMEOUT\n"
        ),
    )
    timed_out = await runner.run(StartRequest(task="timeout", backend="claude"))
    assert timed_out.status == Status.TIMED_OUT
    assert timed_out.result().error is not None
    assert timed_out.result().error.raw_output == (
        "Partial before timeout\nAuthorization: [redacted]\n"
    )
