"""Verify native Claude continuity across independent CLI and required Tasks calls."""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from uuid import uuid4

from tasks_stdio import TASKS, mcp_stdio

FIRST = (
    "社區迎新總預算上限是新臺幣 3000 元。方案一叫鄰里散步，第二個方案專名叫紙船市集。"
    "請在當前工作目錄用 Write 工具建立 budget.txt，只寫 3000，不使用網路工具。"
    "然後用繁體中文簡短列出兩個方案。"
)
SECOND = (
    "第二個做法遇到下雨可以怎麼調整？請寫出上一輪的第二個方案專名和數字預算上限，"
    "使用 Read 工具核對既有的 budget.txt，不修改檔案。"
)
THIRD = "請重新用一句話寫出第二個方案的專名、活動預算上限和雨備做法；不要修改任何檔案。"
BINDING = ("backend", "session_id", "workspace")
ENTRY = [sys.executable, "-c", "from drydock_agents.interfaces.cli import main; main()"]


def record(event, result):
    print(
        json.dumps({"event": event, "result": result}, ensure_ascii=False), flush=True
    )


def binding(result):
    return {field: result[field] for field in BINDING}


def check(result, prior=None):
    assert result.get("status") == "completed", result.get("error", result)
    assert (
        result["metadata"]["exit_code"] == 0
        and result["metadata"]["exit_signal"] is None
    )
    assert result["response"] and result["response"]["answer"]
    answer = result["response"]["answer"]
    assert (Path(result["workspace"]) / "budget.txt").read_text().strip() == "3000"
    assert "round" not in result
    if prior is not None:
        assert binding(result) == binding(prior)
        assert result["request"]["permissions"]["web"] is False
        assert "3000" in answer.replace(",", "") or "三千" in answer
        assert "紙船市集" in answer


async def cli(env, cwd, operation, prompt, **options):
    arguments = []
    for key, value in options.items():
        option = "--" + key.replace("_", "-")
        if value is False:
            continue
        if value is True:
            arguments.append(option)
        else:
            arguments.extend((option, value))
    process = await asyncio.create_subprocess_exec(
        *ENTRY,
        operation,
        "--json",
        *arguments,
        cwd=cwd,
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate(prompt.encode())
    assert stdout, stderr.decode()
    return process.returncode, json.loads(stdout)


async def main(args):
    scratch = args.scratch.resolve()
    scratch.mkdir(mode=0o700)
    env = dict(os.environ, DRY_WORKER_WORKSPACE_ROOT=str(scratch / "workspaces"))
    options = dict(backend="claude", model=args.model, web=True)
    code, first = await cli(env, scratch, "start", FIRST, **options)
    record("cli_start", first)
    assert code == 0, first
    check(first)
    code, second = await cli(env, scratch, "resume", SECOND, **binding(first))
    record("cli_resume", second)
    assert code == 0, second
    check(second, first)

    code, missing = await cli(
        env,
        scratch,
        "resume",
        "請只回答測試。",
        **(binding(first) | {"session_id": str(uuid4())}),
    )
    record("native_unknown_session", missing)
    assert code == 1 and missing["error"]["code"] == "session_unavailable", missing

    async with mcp_stdio(ENTRY, scratch, env=env) as mcp:
        capabilities = (await mcp.request("server/discover", {}))["result"][
            "capabilities"
        ]
        assert TASKS in capabilities["extensions"]
        start = await mcp.start(task=FIRST, **options)
        record("mcp_start_handle", start)
        mcp_first = (await mcp.terminal(start, timeout=120))["result"][
            "structuredContent"
        ]
        record("mcp_start", mcp_first)
        check(mcp_first)
        code, cross = await cli(env, scratch, "resume", SECOND, **binding(mcp_first))
        record("cross_cli_resume", cross)
        assert code == 0, cross
        check(cross, mcp_first)
        continuation = await mcp.call_task("resume", task=THIRD, **binding(cross))
        record("mcp_resume_handle", continuation)
        assert start["taskId"] != continuation["taskId"]
        last = (await mcp.terminal(continuation, timeout=120))["result"][
            "structuredContent"
        ]
        record("mcp_resume", last)
        check(last, mcp_first)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch", type=Path)
    parser.add_argument("--model", default="sonnet")
    asyncio.run(main(parser.parse_args()))
