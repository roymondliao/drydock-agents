"""Run native Codex through CLI and MCP Tasks with the same thread and workspace."""

import argparse
import asyncio
import os
from pathlib import Path
from uuid import uuid4

from session_acceptance import ENTRY, binding, cli, record
from tasks_stdio import TASKS, mcp_stdio


async def main(root):
    root = root.resolve()
    root.mkdir(mode=0o700)
    env = dict(os.environ, DRY_WORKER_WORKSPACE_ROOT=str(root / "workspaces"))
    marker = "CODEX-" + uuid4().hex[:8]
    first_prompt = (
        f"Remember this acceptance code for the next turn: {marker}. "
        "Reply only with the code. Do not use web, tools, or files."
    )
    ask = "Reply only with the acceptance code from the previous turn. Do not use tools or files."
    code, first = await cli(
        env, root, "start", first_prompt, backend="codex", effort="low"
    )
    assert code == 0 and first["status"] == "completed", first
    assert marker in first["response"]["answer"]
    assert (
        first["request"]["effort"] == "low"
        and first["request"]["permissions"]["web_search"] == "disabled"
    )
    record(
        "cli_start",
        binding(first)
        | {
            "effort": first["request"]["effort"],
            "exit_code": first["metadata"]["exit_code"],
            "version": first["metadata"]["version"],
            "response": first["response"]["answer"],
        },
    )
    invalid = binding(first) | {"session_id": str(uuid4())}
    async with mcp_stdio(ENTRY, root, env=env) as mcp:
        discovered = (await mcp.request("server/discover", {}))["result"]
        assert TASKS in discovered["capabilities"]["extensions"], discovered
        handle = await mcp.call_task("resume", task=ask, web=True, **binding(first))
        terminal = await mcp.terminal(handle, timeout=180)
        resumed = terminal["result"]["structuredContent"]
        assert resumed["status"] == "completed", resumed
        assert (
            binding(resumed) == binding(first)
            and marker in resumed["response"]["answer"]
        )
        assert (
            "round" not in resumed and resumed["request"]["effort"] == "backend_default"
        )
        assert resumed["request"]["permissions"]["web_search"] == "live"
        record(
            "mcp_resume",
            binding(resumed)
            | {
                "taskId": handle["taskId"],
                "exit_code": resumed["metadata"]["exit_code"],
                "response": resumed["response"]["answer"],
            },
        )

        invalid_task = await mcp.call_task("resume", task=ask, **invalid)
        invalid_terminal = await mcp.terminal(invalid_task)
        invalid_result = invalid_terminal["result"]["structuredContent"]
        assert invalid_result["error"]["code"] == "session_unavailable", invalid_result
        assert "codex profile" in invalid_result["error"]["remedy"]
        record(
            "mcp_unknown_thread",
            {
                "error": invalid_result["error"],
                "exit_code": invalid_result["metadata"]["exit_code"],
            },
        )

    code, missing = await cli(env, root, "resume", ask, **invalid)
    assert code == 1 and missing["error"]["code"] == "session_unavailable", missing
    record(
        "unknown_thread",
        {
            "error": missing["error"],
            "exit_code": missing["metadata"]["exit_code"],
        },
    )
    code, malformed = await cli(
        env, root, "resume", ask, effort="phase4-invalid", **binding(first)
    )
    assert code == 1 and malformed["error"]["code"] == "unsupported_effort", malformed
    record(
        "unsupported_effort",
        {
            "error": malformed["error"],
            "exit_code": malformed["metadata"]["exit_code"],
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    asyncio.run(main(parser.parse_args().root))
