"""Exercise Phase 1 through the actual Codex app-server MCP client."""

import argparse
import asyncio
import json
import os
import shutil
import sys
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

from tasks_stdio import TASKS, mcp_stdio

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
QUESTION = "社區迎新活動有哪些做法？"
MODEL = "claude-sonnet-4-6"
EFFORT = "medium"


def record(event, **data):
    print(
        json.dumps(
            {
                "event": event,
                "utc": datetime.now(UTC).isoformat(),
                **data,
            },
            ensure_ascii=False,
        ),
        flush=True,
    )


class Codex:
    def __init__(self, process):
        self.process = process
        self.number = 0

    async def request(self, method, params, *, notify=False, timeout=25):
        message = {"method": method, "params": params}
        if not notify:
            self.number += 1
            message["id"] = self.number
        self.process.stdin.write(
            json.dumps(message, ensure_ascii=False).encode() + b"\n"
        )
        await self.process.stdin.drain()
        if notify:
            return None
        async with asyncio.timeout(timeout):
            while line := await self.process.stdout.readline():
                reply = json.loads(line)
                if reply.get("id") == self.number:
                    return reply
        raise RuntimeError(f"Codex disconnected during {method}.")

    async def tool(self, thread, name, *, timeout=25, **arguments):
        reply = await self.request(
            "mcpServer/tool/call",
            {
                "threadId": thread,
                "server": "drydock_phase1",
                "tool": name,
                "arguments": arguments,
            },
            timeout=timeout,
        )
        if "error" in reply:
            return {"host_error": reply["error"]}
        result = reply["result"]
        if result.get("isError") or "structuredContent" not in result:
            return {"host_error": result}
        return result["structuredContent"]


async def modern(args, scratch, entry):
    scratch.mkdir(mode=0o700)
    env = dict(os.environ, DRY_WORKER_WORKSPACE_ROOT=str(scratch / "workspaces"))
    if not args.native:
        env["FIXTURE_DELAY"] = str(args.fixture_delay)
    async with mcp_stdio(entry, scratch, env=env) as session:
        discovered = (await session.request("server/discover", {}))["result"]
        assert TASKS in discovered["capabilities"]["extensions"], discovered
        record("modern_discover", result=discovered, fastmcp=version("fastmcp"))
        for web in (False, True) if args.native else (False,):
            handle = await session.start(
                task=QUESTION, backend="claude", model=MODEL, effort=EFFORT, web=web
            )
            record("modern_handle", web=web, result=handle)
            subscription = await session.send(
                "subscriptions/listen",
                {"notifications": {"taskIds": [handle["taskId"]]}},
                modern=True,
            )
            # Observe the stream before issuing tasks/get, then use standard polling.
            subscription_reply = None
            try:
                async with asyncio.timeout(
                    args.fixture_delay + 1 if not args.native else 2
                ):
                    subscription_reply = await session.receive(subscription)
            except TimeoutError:
                pass
            terminal = await session.terminal(handle, timeout=930)
            subscription_messages = session.other_messages[:]
            session.other_messages.clear()
            record(
                "modern_delivery",
                web=web,
                result=terminal,
                subscription_reply=subscription_reply,
                subscription_messages=subscription_messages,
                retrieval="tasks/get",
            )
            if not args.native:
                result = terminal["result"]["structuredContent"]
                assert result["status"] == "completed", terminal
                assert result["metadata"]["exit_code"] == 0
                assert (
                    result["response"]["answer"]
                    == f"第一段 🌱\n\n{QUESTION}\n第二段　再見。\n"
                )


async def legacy_codex(args, scratch, entry):
    scratch.mkdir(mode=0o700)
    handshake = scratch / "handshake.jsonl"
    workspaces = scratch / "workspaces"
    env = dict(os.environ, DRY_WORKER_WORKSPACE_ROOT=str(workspaces))
    if not args.native:
        env["FIXTURE_DELAY"] = str(args.fixture_delay)
    config_dir = scratch / "codex"
    config_dir.mkdir(mode=0o700)
    (config_dir / "config.toml").write_text(
        "\n".join(
            (
                "[features]",
                "responses_websocket_v2 = false",
                "[mcp_servers.drydock_phase1]",
                f"command = {json.dumps(sys.executable)}",
                "args = "
                + json.dumps(
                    [str(FIXTURES / "stdio_tap.py"), str(handshake), *entry, "mcp"]
                ),
                "[mcp_servers.drydock_phase1.env]",
                f"DRY_WORKER_WORKSPACE_ROOT = {json.dumps(str(workspaces))}",
            )
        )
        + "\n",
        encoding="utf-8",
    )
    process = await asyncio.create_subprocess_exec(
        args.codex,
        "app-server",
        cwd=scratch,
        env=dict(env, CODEX_HOME=str(config_dir)),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        codex = Codex(process)
        init = await codex.request(
            "initialize",
            {"clientInfo": {"name": "dry-worker-acceptance", "version": "1"}},
        )
        record("codex_app_server", result=init["result"])
        await codex.request("initialized", {}, notify=True)
        opened = await codex.request(
            "thread/start",
            {
                "cwd": str(scratch),
                "ephemeral": True,
                "approvalPolicy": "never",
                "sandbox": "workspace-write",
            },
        )
        thread = opened["result"]["thread"]["id"]
        record("codex_backends", result=await codex.tool(thread, "list_backends"))
        trace = [json.loads(line) for line in handshake.read_text().splitlines()]
        for message in trace:
            record("codex_mcp_handshake", **message)
        discovery = [
            row["message"].get("result", {})
            for row in trace
            if row["direction"] == "response"
        ]
        if any(
            TASKS in reply.get("capabilities", {}).get("extensions", {})
            for reply in discovery
        ):
            record(
                "codex_tasks_advertised",
                note="Use modern mode to inspect raw task handles and subscriptions.",
            )
            return
        # Intentionally exercise the required-mode refusal before using the CLI.
        refused = await codex.tool(
            thread, "start", task=QUESTION, backend="claude", model=MODEL, effort=EFFORT
        )
        record("codex_tasks_refused", result=refused)
        rejection = refused["host_error"]
        assert rejection["code"] == -32021, refused
        assert TASKS in rejection["data"]["requiredCapabilities"]["extensions"], refused
        assert "worker 尚未啟動" in rejection["message"], refused
        assert not workspaces.exists(), "Legacy call unexpectedly launched a worker"
        for web in (False, True) if args.native else (False,):
            worker = await asyncio.create_subprocess_exec(
                *entry,
                "start",
                "--backend",
                "claude",
                "--model",
                MODEL,
                "--effort",
                EFFORT,
                "--json",
                *(["--web"] if web else []),
                cwd=scratch,
                env=env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            record("cli_background_spawned", web=web, pid=worker.pid)
            stdout, stderr = await worker.communicate(QUESTION.encode())
            result = json.loads(stdout)
            record(
                "cli_background_exit",
                web=web,
                exit_code=worker.returncode,
                result=result,
                stderr=stderr.decode(),
            )
            if not args.native:
                assert worker.returncode == 0 and result["response"][
                    "answer"
                ].startswith("第一段")
    finally:
        assert process.stdin is not None
        process.stdin.close()
        try:
            await asyncio.wait_for(process.wait(), 12)
        except TimeoutError:
            process.terminate()
            await process.wait()


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch", type=Path, help="New directory for acceptance data.")
    parser.add_argument("--mode", choices=["both", "modern", "codex"], default="both")
    parser.add_argument("--codex", default=shutil.which("codex"))
    parser.add_argument("--dry-worker", default=shutil.which("dry-worker"))
    parser.add_argument(
        "--native",
        action="store_true",
        help="Use installed Claude and its native login.",
    )
    parser.add_argument("--fixture-delay", type=float, default=1.0)
    args = parser.parse_args()
    if args.mode != "modern" and not args.codex:
        parser.error("Install Codex or pass its path.")
    if args.native and not args.dry_worker:
        parser.error("Install dry-worker or pass its path.")
    if not 0 <= args.fixture_delay <= 900:
        parser.error("Fixture delay must be between 0 and 900 seconds.")
    args.scratch = args.scratch.resolve()
    args.scratch.mkdir(mode=0o700)
    entry = (
        [args.dry_worker]
        if args.native
        else [sys.executable, str(FIXTURES / "entry.py")]
    )
    if args.mode != "codex":
        await modern(args, args.scratch / "modern", entry)
    if args.mode != "modern":
        await legacy_codex(args, args.scratch / "legacy-codex", entry)


if __name__ == "__main__":
    asyncio.run(main())
