"""Observe a real Claude Read and its model-facing context with a local model stub."""

import json
import os
import shutil
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from drydock_agents.adapters.claude import ClaudeAdapter
from drydock_agents.core.schemas import Status, TaskResult


def message_stream(block: dict, update: dict, reason: str) -> bytes:
    usage = {"input_tokens": 10, "output_tokens": 5}
    message = {
        "id": "msg_fixture",
        "type": "message",
        "role": "assistant",
        "model": "claude-sonnet-5-5",
        "content": [],
        "stop_reason": None,
        "usage": usage,
    }
    events = (
        {"type": "message_start", "message": message},
        {"type": "content_block_start", "index": 0, "content_block": block},
        {"type": "content_block_delta", "index": 0, "delta": update},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": reason}, "usage": usage},
        {"type": "message_stop"},
    )
    return "".join(
        f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events
    ).encode()


def answer_stream(body: dict, answer: dict, tool_id: str) -> bytes:
    tools = [tool["name"] for tool in body.get("tools", [])]
    content = [
        item
        for message in body["messages"]
        if isinstance(message["content"], list)
        for item in message["content"]
    ]
    if "StructuredOutput" in tools and not any(
        item.get("type") == "tool_use" and item.get("id") == tool_id for item in content
    ):
        return message_stream(
            {
                "type": "tool_use",
                "id": tool_id,
                "name": "StructuredOutput",
                "input": {},
            },
            {"type": "input_json_delta", "partial_json": json.dumps(answer)},
            "tool_use",
        )
    return message_stream(
        {"type": "text", "text": ""},
        {"type": "text_delta", "text": json.dumps(answer)},
        "end_turn",
    )


@pytest.mark.skipif(
    os.environ.get("DRY_WORKER_TEST_NATIVE_CLAUDE") != "1",
    reason="requires an installed Claude CLI and loopback access",
)
def test_path_rule_after_native_read(tmp_path: Path) -> None:
    executable = shutil.which("claude")
    assert executable
    workspace = tmp_path / "workspace"
    rules = workspace / ".claude" / "rules"
    rules.mkdir(parents=True)
    rule_marker = "SCOPED_RULE_EVIDENCE_6E29"
    (rules / "python.md").write_text(
        f"---\npaths:\n  - '**/*.py'\n---\n{rule_marker}\n"
    )
    target = workspace / "sample.py"
    file_marker = "SAMPLE_FILE_EVIDENCE_71CA"
    target.write_text(f"# {file_marker}\n")
    prompt = "Use Read on sample.py, then reply OK."
    requests = []
    mode = ""

    class MessagesAPI(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path.split("?")[0] != "/v1/messages" or prompt not in json.dumps(
                body.get("messages")
            ):
                self.send_error(404)
                return
            requests.append(body)
            if len(requests) == 1:
                response = message_stream(
                    {
                        "type": "tool_use",
                        "id": "toolu_read",
                        "name": "Read",
                        "input": {},
                    },
                    {
                        "type": "input_json_delta",
                        "partial_json": json.dumps({"file_path": str(target)}),
                    },
                    "tool_use",
                )
            elif mode == "baseline":
                response = message_stream(
                    {"type": "text", "text": ""},
                    {"type": "text_delta", "text": "OK"},
                    "end_turn",
                )
            else:
                response = answer_stream(
                    body, {"answer": "OK", "artifacts": []}, "toolu_structured"
                )
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

    model = "claude-sonnet-5-5"
    task = TaskResult(
        status=Status.PREPARING,
        backend="claude",
        executable=executable,
        model=model,
        effort="backend_default",
        web=False,
        timeout_s=30,
        host="test",
    )
    worker, _ = ClaudeAdapter().command(task, workspace)
    baseline = [
        executable,
        "-p",
        "--tools",
        "Read",
        "--model",
        model,
        "--strict-mcp-config",
    ]
    with ThreadingHTTPServer(("127.0.0.1", 0), MessagesAPI) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for mode, argv in (("baseline", baseline), ("dry", worker.argv)):
                requests.clear()
                profile = tmp_path / mode
                profile.mkdir()
                env = {
                    "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
                    "SHELL": "/bin/bash",
                    "HOME": str(profile),
                    "CLAUDE_CONFIG_DIR": str(profile),
                    "CLAUDE_SECURESTORAGE_CONFIG_DIR": str(profile),
                    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
                    "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_port}",
                    "ANTHROPIC_API_KEY": "local-fixture",
                }
                result = subprocess.run(
                    [*argv, "--no-session-persistence"],
                    env=env,
                    cwd=workspace,
                    input=prompt,
                    text=True,
                    capture_output=True,
                    timeout=25,
                    check=True,
                )
                if mode == "dry":
                    assert json.loads(result.stdout)["structured_output"] == {
                        "answer": "OK",
                        "artifacts": [],
                    }
                before, after = requests[:2]
                assert rule_marker not in json.dumps(before)
                assert file_marker not in json.dumps(before)
                results = [
                    part
                    for msg in after["messages"]
                    if isinstance(msg["content"], list)
                    for part in msg["content"]
                    if part.get("type") == "tool_result"
                    and part.get("tool_use_id") == "toolu_read"
                ]
                assert len(results) == 1 and file_marker in json.dumps(results[0])
                assert not results[0].get("is_error")
                context = json.dumps([after.get("system"), after["messages"]])
                assert (rule_marker in context) == (mode == "baseline"), mode
        finally:
            server.shutdown()
            thread.join()
