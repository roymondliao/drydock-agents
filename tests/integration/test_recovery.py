import asyncio
import json
import signal
from pathlib import Path

import pytest
from session_acceptance import binding
from tasks_stdio import mcp_stdio

A = "gate-A: 活動規劃只能用 3119 元。"
B = "邀請文字須提到藍鵲門。"
ASK = "請只重述之前的限制。"
INTERRUPT = "fixture-interrupted-resume"


@pytest.fixture
def recovery(fixture_env, monkeypatch):
    directory = fixture_env / "controls"
    directory.mkdir()
    monkeypatch.setenv("FIXTURE_RECOVERY_DIR", str(directory))
    return directory


async def ready(marker):
    async with asyncio.timeout(8):
        while not marker.exists():
            await asyncio.sleep(0.02)


async def result_of(mcp, handle):
    state = await mcp.terminal(handle)
    assert state["taskId"] == handle["taskId"]
    assert state["status"] == "completed", state
    return state["result"]["structuredContent"]


async def resume(mcp, prior, task=ASK):
    return await mcp.call_task("resume", task=task, **binding(prior))


@pytest.mark.asyncio
async def test_reverse_delivery_independent_resumes_and_manual_handoff(
    fixture_entry,
    fixture_env,
    recovery,
):
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        a = await mcp.start(backend="claude", task=A)
        await ready(recovery / f"ready-{mcp.process.pid}")
        b = await mcp.start(backend="claude", task=B)
        try:
            b_result = await result_of(mcp, b)
            still_running = await mcp.request("tasks/get", {"taskId": a["taskId"]})
            assert still_running["result"]["status"] == "working"
        finally:
            (recovery / "release").touch()
        a_result = await result_of(mcp, a)
        assert a_result["session_id"] != b_result["session_id"]
        assert a_result["workspace"] != b_result["workspace"]
        assert (
            "3119" in a_result["response"]["answer"]
            and "藍鵲門" not in a_result["response"]["answer"]
        )
        assert (
            "藍鵲門" in b_result["response"]["answer"]
            and "3119" not in b_result["response"]["answer"]
        )
        offset = b_result["response"]["answer"].index("藍鵲門")
        selected = b_result["response"]["answer"][offset : offset + len("藍鵲門")]
        handoff = await result_of(
            mcp,
            await mcp.start(
                backend="claude", task=f"選定的邀請事實：{selected}。請改寫成一句邀請。"
            ),
        )
        for field in ("session_id", "workspace"):
            assert len({r[field] for r in (a_result, b_result, handoff)}) == 3
        assert (
            selected in handoff["response"]["answer"]
            and "3119" not in handoff["response"]["answer"]
        )
        assert (Path(b_result["workspace"]) / "received.txt").read_text() == B
        a_next, b_next = await resume(mcp, a_result), await resume(mcp, b_result)
        assert len({h["taskId"] for h in (a, b, a_next, b_next)}) == 4
        for prior, handle, own, other in (
            (b_result, b_next, "藍鵲門", "3119"),
            (a_result, a_next, "3119", "藍鵲門"),
        ):
            continued = await result_of(mcp, handle)
            assert binding(continued) == binding(prior)
            assert (
                own in continued["response"]["answer"]
                and other not in continued["response"]["answer"]
            )

        (Path(a_result["workspace"]) / "fixture-session").unlink()
        rejected = await result_of(mcp, await resume(mcp, a_result))
        assert rejected["status"] == "failed"
        assert rejected["error"]["code"] == "session_unavailable"
        b_still_works = await result_of(mcp, await resume(mcp, b_result))
        assert b_still_works["status"] == "completed"
        assert binding(b_still_works) == binding(b_result)
        assert "藍鵲門" in b_still_works["response"]["answer"]


@pytest.mark.asyncio
async def test_worker_exit_returns_diagnosis_and_preserves_artifact(
    fixture_entry,
    fixture_env,
    worker_cli,
    recovery,
):
    prompt = "fixture-worker-crash"
    cli = worker_cli("start", "--backend", "claude", "--json", prompt=prompt.encode())
    assert cli.returncode == 1
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        failed = await result_of(mcp, await mcp.start(backend="claude", task=prompt))
        assert "result" in (await mcp.request("tools/list", {}))
    for result in (json.loads(cli.stdout), failed):
        assert result["status"] == "failed"
        assert (
            result["metadata"]["exit_code"] == 7
            and result["metadata"]["exit_signal"] is None
        )
        assert result["error"]["message"] and result["error"]["remedy"]
        assert "after writing" in result["error"]["detail"]
        assert (
            Path(result["workspace"]) / "crash-note.txt"
        ).read_text() == "Written before worker exit.\n"
    assert (recovery / "launches").read_text().splitlines() == [prompt, prompt]


@pytest.mark.asyncio
async def test_cli_runner_dies_before_stdout(fixture_env, fixture_entry, recovery):
    cli = await asyncio.create_subprocess_exec(
        *fixture_entry,
        "start",
        "--backend",
        "claude",
        "--json",
        cwd=fixture_env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    delivery = asyncio.create_task(cli.communicate(A.encode()))
    try:
        await ready(recovery / f"ready-{cli.pid}")
        cli.kill()
        stdout, _ = await asyncio.wait_for(delivery, 8)
        assert cli.returncode == -signal.SIGKILL and not stdout
        await ready(recovery / f"stopped-{cli.pid}")
        (artifact,) = list((fixture_env / "workspaces").glob("*/received.txt"))
        assert artifact.read_text() == A
        assert (recovery / "launches").read_text().splitlines() == [A]
    finally:
        if cli.returncode is None:
            cli.kill()
            await cli.wait()


@pytest.mark.asyncio
async def test_mcp_runner_loss_invalidates_handles_but_explicit_resume_works(
    fixture_env,
    fixture_entry,
    recovery,
):
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        try:
            start = await mcp.start(backend="claude", task=B)
            known = await result_of(mcp, start)
            interrupted = await resume(mcp, known, INTERRUPT)
            await ready(recovery / f"ready-{mcp.process.pid}")
        finally:
            mcp.kill()
        assert mcp.process.stdout is not None
        assert await asyncio.wait_for(mcp.process.stdout.read(), 8) == b""
        await ready(recovery / f"stopped-{mcp.process.pid}")

    async with mcp_stdio(fixture_entry, fixture_env) as restarted:
        for handle in (start, interrupted):
            stale = await restarted.request("tasks/get", {"taskId": handle["taskId"]})
            assert stale["error"]["code"] == -32602
        launches = recovery / "launches"
        assert launches.read_text().splitlines() == [B, INTERRUPT]
        explicit = await resume(restarted, known, ASK)
        result = await result_of(restarted, explicit)
        assert binding(result) == binding(known)
        assert "藍鵲門" in result["response"]["answer"]
        assert launches.read_text().splitlines() == [B, INTERRUPT, ASK]
        assert (Path(known["workspace"]) / "received.txt").read_text() == B
