"""Minimal wire client for Phase 1's STDIO Tasks acceptance."""

import asyncio
import json
import signal
from contextlib import asynccontextmanager

TASKS = "io.modelcontextprotocol/tasks"
VERSION = "2026-07-28"


class McpSession:
    def __init__(self, process):
        self.process = process
        self.next_id = 0
        self.other_messages = []
        self.expected_exit = 0

    async def send(
        self, method, params, *, notification=False, modern=None, capabilities=None
    ):
        if modern is not None:
            params = {
                **params,
                "_meta": {
                    **params.get("_meta", {}),
                    "io.modelcontextprotocol/protocolVersion": VERSION,
                    "io.modelcontextprotocol/clientInfo": {
                        "name": "drydock-stdio-test",
                        "version": "1",
                    },
                    "io.modelcontextprotocol/clientCapabilities": (
                        capabilities
                        if capabilities is not None
                        else {"extensions": {TASKS: {}}}
                        if modern
                        else {}
                    ),
                },
            }
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notification:
            self.next_id += 1
            message["id"] = self.next_id
        self.process.stdin.write(json.dumps(message).encode() + b"\n")
        await self.process.stdin.drain()
        return message.get("id")

    async def receive(self, request_id):
        async with asyncio.timeout(12):
            while line := await self.process.stdout.readline():
                message = json.loads(line)
                if message.get("id") == request_id:
                    return message
                self.other_messages.append(message)
        raise AssertionError(await self.process.stderr.read())

    async def request(self, method, params, *, modern=True, capabilities=None):
        return await self.receive(
            await self.send(method, params, modern=modern, capabilities=capabilities)
        )

    async def start(self, **arguments):
        return await self.call_task("start", **arguments)

    async def call_task(self, tool, **arguments):
        reply = await self.request("tools/call", {"name": tool, "arguments": arguments})
        result = reply["result"]
        assert result["resultType"] == "task" and result["taskId"], reply
        return result

    async def terminal(self, handle, *, timeout=15):
        async with asyncio.timeout(timeout):
            while True:
                reply = await self.request("tasks/get", {"taskId": handle["taskId"]})
                result = reply["result"]
                if result["status"] != "working":
                    return result
                await asyncio.sleep(result.get("pollIntervalMs", 100) / 1000)

    def kill(self):
        self.process.kill()
        self.expected_exit = -signal.SIGKILL

    async def close(self):
        self.process.stdin.close()
        return await asyncio.wait_for(self.process.wait(), 12)


@asynccontextmanager
async def mcp_stdio(entry, cwd, *, env=None):
    process = await asyncio.create_subprocess_exec(
        *entry,
        "mcp",
        cwd=cwd,
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    session = McpSession(process)
    try:
        yield session
    finally:
        try:
            assert process.stderr is not None
            assert await session.close() == session.expected_exit, (
                await process.stderr.read()
            )
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
