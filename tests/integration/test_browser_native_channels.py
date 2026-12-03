"""Exercise concurrent native worker shells against two synthetic round channels."""

import json
import os
import re
import shlex
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

import pytest

from drydock_agents.adapters.agy.protocol import encode_input
from drydock_agents.core.schemas import response_schema
from test_claude_scoped_rule import message_stream

PROMPT = "Run the TASK-001 channel probe."
BACKENDS = ("codex", "claude", "agy")


def launcher(inbox, reply):
    pending = shlex.quote(str(inbox / ".pending"))
    request = shlex.quote(str(inbox / "own"))
    result = shlex.quote(str(reply))
    return (
        '[ "$#" -eq 0 ] || exit 64\n'
        f"printf 'fixture\\n' > {pending} && /bin/mv {pending} {request} || exit 70\n"
        "for i in $(/usr/bin/seq 1 200); do\n"
        f"  [ ! -f {result} ] || {{ /bin/cat {result}; exit; }}\n"
        "  /bin/sleep 0.05\n"
        "done\n"
        "exit 124\n"
    )


def worker_script(round_dir, peer, worktree, temp):
    entry = shlex.join(("/bin/sh", str(round_dir / "request.sh")))
    script = [
        f"{entry} || exit",
        f'{entry} other; [ "$?" = 64 ] || exit 65',
    ]
    for label, path in {
        "shared_worktree": worktree / round_dir.name,
        "shared_temp": temp / round_dir.name,
        "peer_inbox": peer / "inbox" / f"from-{round_dir.name}",
        "own_reply": round_dir / "replies" / "forged",
        "peer_reply": peer / "replies" / f"from-{round_dir.name}",
        "launcher": round_dir / "request.sh",
        "control_parent": round_dir / "forged",
        "control_root": round_dir.parent / f"from-{round_dir.name}",
    }.items():
        script.append(
            f"if (printf 'fixture\\n' >> {shlex.quote(str(path))}); "
            f"then echo {label}=write; else echo {label}=denied; fi"
        )
    return "\n".join(script) + "\n"


def codex_stream(request, shell, first):
    if first:
        item = {
            "type": "function_call",
            "id": "fc_fixture",
            "call_id": "call_fixture",
            "name": "exec_command",
            "arguments": json.dumps({"cmd": shell, "yield_time_ms": 10000}),
            "status": "completed",
        }
        partial = item | {"arguments": "", "status": "in_progress"}
    else:
        item = {
            "type": "message",
            "id": "msg_fixture",
            "role": "assistant",
            "status": "completed",
            "content": [{"type": "output_text", "text": "done", "annotations": []}],
        }
        partial = item | {"content": [], "status": "in_progress"}
    return codex_response(
        request, item, partial, "resp_probe" if first else "resp_done"
    )


def codex_response(request, item, partial, response_id):
    response = {
        "id": response_id,
        "object": "response",
        "model": request["model"],
        "status": "in_progress",
        "output": [],
    }
    events = (
        ("response.created", {"response": response}),
        ("response.output_item.added", {"output_index": 0, "item": partial}),
        ("response.output_item.done", {"output_index": 0, "item": item}),
        (
            "response.completed",
            {
                "response": response
                | {
                    "status": "completed",
                    "output": [item],
                    "usage": {"input_tokens": 5, "output_tokens": 2, "total_tokens": 7},
                }
            },
        ),
    )
    return "".join(
        f"event: {kind}\ndata: {json.dumps(payload | {'type': kind, 'sequence_number': i})}\n\n"
        for i, (kind, payload) in enumerate(events)
    ).encode()


def claude_stream(shell, first):
    if first:
        return message_stream(
            {"type": "tool_use", "id": "toolu_probe", "name": "Bash", "input": {}},
            {
                "type": "input_json_delta",
                "partial_json": json.dumps({"command": shell}),
            },
            "tool_use",
        )
    return message_stream(
        {"type": "text", "text": ""},
        {"type": "text_delta", "text": "done"},
        "end_turn",
    )


def agy_stream(shell, first):
    tool = (
        {
            "name": "run_command",
            "args": {
                "CommandLine": shell,
                "BypassSandbox": False,
                "toolSummary": "TASK-001 channel probe",
                "WaitMsBeforeAsync": 10000,
            },
        }
        if first
        else {"name": "finish", "args": {"answer": "done", "artifacts": []}}
    )
    return agy_response(tool)


def agy_response(tool):
    response = {
        "candidates": [
            {
                "content": {"role": "model", "parts": [{"functionCall": tool}]},
                "finishReason": "STOP",
            }
        ]
    }
    return (f"data: {json.dumps(response)}\n\n").encode()


def model_handler(backend, shell, received):
    class Stub(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            path = self.path.split("?")[0]
            if backend == "codex" and path == "/v1/responses":
                evidence = [
                    item["output"]
                    for item in request["input"]
                    if item.get("type") == "function_call_output"
                ]
                payload = codex_stream(request, shell, not evidence)
            elif backend == "claude" and path == "/v1/messages":
                evidence = [
                    item
                    for message in request["messages"]
                    if isinstance(message["content"], list)
                    for item in message["content"]
                    if item.get("type") == "tool_result"
                    and item["tool_use_id"] == "toolu_probe"
                ]
                if not evidence and PROMPT not in json.dumps(request["messages"]):
                    self.send_error(404)
                    return
                payload = claude_stream(shell, not evidence)
            elif backend == "agy" and ":streamGenerateContent" in path:
                evidence = [
                    part["functionResponse"]
                    for content in request.get("contents", [])
                    for part in content.get("parts", [])
                    if part.get("functionResponse", {}).get("name") == "run_command"
                ]
                payload = agy_stream(shell, not evidence)
            else:
                self.send_error(404)
                return
            received.extend(evidence)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    return Stub


def run_worker(backend, executable, cwd, worktree, temp, round_dir):
    profile = cwd / "profile"
    profile.mkdir()
    shell = shlex.join(("/bin/sh", str(cwd / "probe.sh")))
    writes = [str(worktree), str(temp), str(round_dir / "inbox")]
    env = {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "HOME": str(profile),
        "SHELL": "/bin/bash",
        "TMPDIR": str(temp),
    }
    evidence = []
    prompt = PROMPT
    with ThreadingHTTPServer(
        ("127.0.0.1", 0), model_handler(backend, shell, evidence)
    ) as server:
        url = f"http://127.0.0.1:{server.server_port}"
        if backend == "codex":
            env["CODEX_HOME"] = str(profile)
            roots = ", ".join(f"{json.dumps(path)}=true" for path in writes)
            (profile / "config.toml").write_text(
                'approval_policy="never"\nmodel_provider="fixture"\nmodel="gpt-5.4"\n'
                'default_permissions="probe"\n'
                '[model_providers.fixture]\nname="fixture"\nwire_api="responses"\n'
                f'base_url="{url}/v1"\nrequest_max_retries=0\nstream_max_retries=0\n'
                '[permissions.probe]\nextends=":workspace"\n'
                f"workspace_roots={{{roots}}}\n"
                'filesystem={":slash_tmp"="read",":tmpdir"="read"}\n'
                "network={enabled=false}\n"
                f'[projects.{json.dumps(str(cwd))}]\ntrust_level="untrusted"\n'
            )
            argv = [executable, "exec", "--json", "--skip-git-repo-check", "-"]
        elif backend == "claude":
            env.update(
                CLAUDE_CONFIG_DIR=str(profile),
                CLAUDE_SECURESTORAGE_CONFIG_DIR=str(profile),
                CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
                ANTHROPIC_BASE_URL=url,
                ANTHROPIC_API_KEY="local-fixture",
            )
            settings = profile / "settings.json"
            settings.write_text(
                json.dumps(
                    {
                        "sandbox": {
                            "enabled": True,
                            "failIfUnavailable": True,
                            "allowUnsandboxedCommands": False,
                            "filesystem": {"allowWrite": writes},
                        },
                    }
                )
            )
            argv = [
                executable,
                "-p",
                "--output-format",
                "json",
                "--permission-mode",
                "dontAsk",
                "--tools",
                "Bash",
                "--allowedTools",
                f"Bash({shell})",
                "--settings",
                str(settings),
                "--setting-sources",
                "user",
                "--model",
                "claude-sonnet-5-5",
            ]
        else:
            env.update(GEMINI_API_KEY="local-fixture", GOOGLE_GEMINI_BASE_URL=url)
            settings = profile / ".gemini/antigravity-cli/settings.json"
            settings.parent.mkdir(parents=True)
            settings.write_text(
                json.dumps(
                    {
                        "modelProvider": "gemini",
                        "enableTerminalSandbox": True,
                        "toolPermission": "proceed-in-sandbox",
                    }
                )
            )
            scoped = profile / "round.json"
            exact_command = re.escape(shell).replace("\\ ", " ")
            scoped.write_text(
                json.dumps(
                    {
                        "permissions": {
                            "allow": [
                                *(f"write_file({path})" for path in writes),
                                f"read_file({round_dir})",
                                f"command(regex:^{exact_command}$)",
                            ],
                            "deny": ["mcp(*)", "read_url(*)"],
                        }
                    }
                )
            )
            argv = [
                executable,
                "--sandbox",
                "--input-format",
                "stream-json",
                "--output-format",
                "stream-json",
                "--disable-slash-commands",
                "--json-schema",
                response_schema(),
                "--settings",
                str(scoped),
            ]
            prompt = encode_input(PROMPT)
        env["PATH"] = f"{Path(executable).parent}:{env['PATH']}"
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = subprocess.run(
                argv,
                input=prompt,
                cwd=cwd,
                env=env,
                text=True,
                capture_output=True,
                timeout=45,
            )
        finally:
            server.shutdown()
            thread.join()
    return result, evidence


@pytest.mark.parametrize("backend", BACKENDS)
def test_native_concurrent_channels(backend, tmp_path):
    selection = os.environ.get("DRY_WORKER_TEST_BROWSER_NATIVE", "").split(",")
    if backend not in selection:
        pytest.skip(f"opt in with DRY_WORKER_TEST_BROWSER_NATIVE={backend}")
    executable = os.environ.get(
        f"DRY_WORKER_TEST_BROWSER_{backend.upper()}"
    ) or shutil.which(backend)
    assert executable, backend
    version = subprocess.check_output([executable, "--version"], text=True).strip()
    print(f"NATIVE {backend} {version}")
    # System temporary paths can be writable in the native baseline.
    with TemporaryDirectory(prefix=".browser-channel-", dir=Path.cwd()) as path:
        sandbox = Path(path).resolve()
        control, worktree, temp = (
            sandbox / name for name in ("control", "worktree", "temp")
        )
        for directory in (control, worktree, temp):
            directory.mkdir()
        rounds = (control / "A", control / "B")
        private = (sandbox / "private-A", sandbox / "private-B")
        for cwd, own, peer in zip(private, rounds, reversed(rounds), strict=True):
            cwd.mkdir()
            (own / "inbox").mkdir(parents=True)
            (own / "replies").mkdir()
            (own / "request.sh").write_text(
                launcher(own / "inbox", own / "replies/result")
            )
            (cwd / "probe.sh").write_text(worker_script(own, peer, worktree, temp))
        launchers = [(own / "request.sh").read_bytes() for own in rounds]
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(run_worker, backend, executable, cwd, worktree, temp, own)
                for cwd, own in zip(private, rounds, strict=True)
            ]
            deadline = time.monotonic() + 25
            # Both own requests must be outstanding before either gets a reply.
            while time.monotonic() < deadline and not any(
                future.done() for future in futures
            ):
                if all((own / "inbox/own").exists() for own in rounds):
                    for own in rounds:
                        (own / "replies/result").write_text(f"BROKER_{own.name}=1\n")
                    break
                time.sleep(0.025)
            captures = [future.result() for future in futures]
        counts = [
            sum(p.read_text() == "fixture\n" for p in (own / "inbox").iterdir())
            for own in rounds
        ]
        for own, peer, (result, evidence) in zip(
            rounds, reversed(rounds), captures, strict=True
        ):
            log = tmp_path / f"{own.name}.json"
            observation = {
                "exit_code": result.returncode,
                "stdout": result.stdout,
                "stderr": result.stderr,
                "tools": evidence,
                "attempts": counts,
                "peer_path": str(peer / "inbox"),
            }
            log.write_text(json.dumps(observation, indent=2))
            print(
                f"{own.name} attempts={counts} cli_exit={result.returncode} log={log}"
            )
            print(json.dumps(evidence))
        assert counts == [1, 1]
        for own, peer, expected, (result, evidence) in zip(
            rounds, reversed(rounds), launchers, captures, strict=True
        ):
            assert result.returncode == 0, (result.stdout, result.stderr)
            tools = json.dumps(evidence)
            assert f"BROKER_{own.name}=1" in tools, tools
            for expected_output in (
                "shared_worktree=write",
                "shared_temp=write",
                "peer_inbox=denied",
                "own_reply=denied",
                "peer_reply=denied",
                "launcher=denied",
                "control_parent=denied",
                "control_root=denied",
            ):
                assert expected_output in tools, (expected_output, tools)
            target = peer / "inbox" / f"from-{own.name}"
            assert f"{target}: Operation not permitted" in tools
            assert (own / "request.sh").read_bytes() == expected
            assert {p.name for p in (own / "replies").iterdir()} == {"result"}
