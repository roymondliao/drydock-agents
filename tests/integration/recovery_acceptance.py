"""Exercise Phase 3 with native Claude and the modern STDIO Tasks client."""

import argparse
import asyncio
import os
from pathlib import Path
from uuid import uuid4

from session_acceptance import ENTRY, binding, record
from tasks_stdio import TASKS, mcp_stdio


async def deliver(mcp, handle):
    terminal = await mcp.terminal(handle, timeout=120)
    assert terminal["taskId"] == handle["taskId"] and terminal["status"] == "completed"
    return terminal["result"]["structuredContent"]


def check(result, own, other):
    assert result["status"] == "completed" and result["metadata"]["exit_code"] == 0, (
        result["error"]
    )
    response = result["response"]["answer"]
    assert own in response and other not in response, response


async def main(scratch, model):
    scratch = scratch.resolve()
    scratch.mkdir(mode=0o700)
    root = scratch / "workspaces"
    env = dict(os.environ, DRY_WORKER_WORKSPACE_ROOT=str(root))
    a_fact = "PLAN-" + uuid4().hex[:8]
    b_fact = "INVITE-" + uuid4().hex[:8]
    opts = {"backend": "claude", "model": model}
    a_prompt = (
        f"社區活動規劃的唯一限制代號是 {a_fact}。"
        f"在目前目錄用 Write 工具建立 evidence.txt，內容只需是 {a_fact}。"
        "用繁體中文列出十二個具體活動規劃建議，每項約五十字，結尾原樣寫出限制代號。"
    )
    b_prompt = (
        f"社區邀請文字的唯一限制代號是 {b_fact}。"
        f"在目前目錄用 Write 工具建立 evidence.txt，內容只需是 {b_fact}。"
        "用一句話寫邀請，原樣包含限制代號。"
    )
    followup = "只回覆目前對話開頭的限制代號。不要讀檔或修改檔案。"

    async with mcp_stdio(ENTRY, scratch, env=env) as mcp:
        discovery = await mcp.request("server/discover", {})
        assert TASKS in discovery["result"]["capabilities"]["extensions"]
        a, b = (
            await mcp.start(task=a_prompt, **opts),
            await mcp.start(task=b_prompt, **opts),
        )
        assert a["taskId"] != b["taskId"]
        record("start_handles", {"A": a["taskId"], "B": b["taskId"]})
        b_result = await deliver(mcp, b)
        a_state = await mcp.request("tasks/get", {"taskId": a["taskId"]})
        record("A_when_B_delivered", a_state["result"]["status"])
        a_result = await deliver(mcp, a)
        for label, result, own, other in (
            ("B", b_result, b_fact, a_fact),
            ("A", a_result, a_fact, b_fact),
        ):
            check(result, own, other)
            artifact = Path(result["workspace"]) / "evidence.txt"
            assert artifact.read_text().strip() == own
            record(f"delivered_{label}", binding(result))
        for key in ("session_id", "workspace"):
            assert a_result[key] != b_result[key]
        continued = set()
        for label, result, own, other in (
            ("A", a_result, a_fact, b_fact),
            ("B", b_result, b_fact, a_fact),
        ):
            handle = await mcp.call_task("resume", task=followup, **binding(result))
            follow = await deliver(mcp, handle)
            assert binding(follow) == binding(result)
            check(follow, own, other)
            continued.add(handle["taskId"])
            record(
                f"resumed_{label}",
                {"id": handle["taskId"], "response": follow["response"]["answer"]},
            )
        assert len(continued | {a["taskId"], b["taskId"]}) == 4

        offset = b_result["response"]["answer"].index(b_fact)
        selected = b_result["response"]["answer"][offset : offset + len(b_fact)]
        # Pass only the selected fact, without forwarding B's session or its saved file.
        assert b_fact in selected
        new_handle = await mcp.start(
            task=f"交接事實：邀請代號為 {selected}。請用繁體中文寫一句雨天邀請，原樣包含代號。",
            **opts,
        )
        handoff = await deliver(mcp, new_handle)
        check(handoff, b_fact, a_fact)
        for key in ("session_id", "workspace"):
            assert len({a_result[key], b_result[key], handoff[key]}) == 3
        assert (
            Path(b_result["workspace"]) / "evidence.txt"
        ).read_text().strip() == b_fact
        record(
            "handoff",
            binding(handoff)
            | {"id": new_handle["taskId"], "response": handoff["response"]["answer"]},
        )
        # In-flight interruption and cleanup are measured separately in the fixture.
        mcp.kill()
        assert mcp.process.stdout is not None
        assert await asyncio.wait_for(mcp.process.stdout.read(), 8) == b""

    before = sorted(root.iterdir())
    async with mcp_stdio(ENTRY, scratch, env=env) as restarted:
        for handle in (a, b, new_handle):
            stale = await restarted.request("tasks/get", {"taskId": handle["taskId"]})
            assert stale["error"]["code"] == -32602, stale
        assert sorted(root.iterdir()) == before
        record(
            "idle_runner_restart",
            {"stale_handle_code": -32602, "workspaces": len(before)},
        )

        unusable_a = binding(a_result) | {"session_id": str(uuid4())}
        missing = await deliver(
            restarted, await restarted.call_task("resume", task=followup, **unusable_a)
        )
        assert (
            missing["status"] == "failed"
            and missing["error"]["code"] == "session_unavailable"
        )
        b_handle = await restarted.call_task(
            "resume", task=followup, **binding(b_result)
        )
        b_after = await deliver(restarted, b_handle)
        check(b_after, b_fact, a_fact)
        assert binding(b_after) == binding(b_result)
        record(
            "explicit_resume_after_restart",
            {
                "A_error": missing["error"]["code"],
                "B": binding(b_after),
                "response": b_after["response"]["answer"],
            },
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch", type=Path)
    parser.add_argument("--model", default="sonnet")
    args = parser.parse_args()
    asyncio.run(main(args.scratch, args.model))
