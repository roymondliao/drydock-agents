import asyncio
import signal
from pathlib import Path

import pytest

from drydock_agents.adapters import BACKENDS
from drydock_agents.core import execution
from drydock_agents.core import runner as runner_module
from drydock_agents.core.errors import WorkerError
from drydock_agents.core.runner import Runner
from drydock_agents.core.schemas import StartRequest, Status
from drydock_agents.core.settings import Settings


@pytest.fixture
def runner(fixture_env):
    return Runner(Settings.load(), BACKENDS, "fixture")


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
