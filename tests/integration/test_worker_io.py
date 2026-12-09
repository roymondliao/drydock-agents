import json

import pytest
from tasks_stdio import mcp_stdio


@pytest.mark.asyncio
@pytest.mark.parametrize("direction", ("cli", "mcp"))
async def test_cross_entry_explicit_followup_preserves_round_input(
    direction, fixture_env, fixture_entry, worker_cli, monkeypatch
):
    wire = fixture_env / "request.jsonl"
    monkeypatch.setenv("FIXTURE_WORKER_REQUEST", str(wire))
    monkeypatch.setenv("FIXTURE_SESSION_CONTINUATION", "1")
    monkeypatch.setenv(
        "FIXTURE_CANDIDATE",
        json.dumps({"answer": "Unrelated 🌱\n", "artifacts": ["not-created.txt"]}),
    )
    request = {
        "task": "  多行\n```\nprint('x')\n```\r\n",
        "context": "@literal.txt",
        "requirements": ["first", "second"],
    }
    new = {"task": '{"literal":"as task"}'}
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        if direction == "cli":
            cli = worker_cli(
                "start",
                "--backend",
                "claude",
                "--input-format",
                "json",
                "--json",
                prompt=json.dumps(request).encode(),
            )
            assert cli.returncode == 0, cli.stderr
            first = json.loads(cli.stdout)
        else:
            handle = await mcp.start(backend="claude", **request)
            first = (await mcp.terminal(handle))["result"]["structuredContent"]
        assert first["response"] == {
            "answer": "Unrelated 🌱\n",
            "artifacts": ["not-created.txt"],
        }
        assert list(map(json.loads, wire.read_bytes().splitlines())) == [request]
        if direction == "cli":
            handle = await mcp.call_task(
                "resume",
                backend="claude",
                session_id=first["session_id"],
                workspace=first["workspace"],
                **new,
            )
            second = (await mcp.terminal(handle))["result"]["structuredContent"]
        else:
            cli = worker_cli(
                "resume",
                "--backend",
                "claude",
                "--session-id",
                first["session_id"],
                "--workspace",
                first["workspace"],
                "--json",
                prompt=new["task"].encode(),
            )
            assert cli.returncode == 0, cli.stderr
            second = json.loads(cli.stdout)
        assert second["response"] == first["response"]
        assert (
            second["session_id"] == first["session_id"]
            and second["workspace"] == first["workspace"]
        )
        assert list(map(json.loads, wire.read_bytes().splitlines())) == [request, new]


@pytest.mark.asyncio
async def test_contract_diagnostics_match_and_invalid_input_never_launches(
    fixture_env, fixture_entry, worker_cli, monkeypatch
):
    launches = fixture_env / "launches"
    monkeypatch.setenv("FIXTURE_LAUNCH_LOG", str(launches))
    monkeypatch.setenv("FIXTURE_CANDIDATE", '{"answer":"no artifacts field"}')
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        tools = (await mcp.request("tools/list", {}))["result"]["tools"]
        for tool in tools:
            if tool["name"] in ("start", "resume"):
                schema = tool["inputSchema"]
                properties = schema["properties"]
                assert schema["additionalProperties"] is False
                assert properties["context"]["anyOf"] == [
                    {"type": "string"},
                    {"type": "null"},
                ]
                assert properties["requirements"]["items"] == {"type": "string"}
                assert "round_arguments" not in properties
                assert "account_defaults" not in properties
        cli = worker_cli(
            "start",
            "--backend",
            "claude",
            "--input-format",
            "json",
            "--json",
            prompt=b'{"task":"valid","requirements":[3]}',
        )
        assert cli.returncode == 2
        handle = await mcp.start(backend="claude", task="valid", requirements=[3])
        remote = (await mcp.terminal(handle))["result"]["structuredContent"]
        assert json.loads(cli.stdout) == remote
        assert remote["error"]["field"] == "requirements[0]"
        assert not launches.exists()
        cli = worker_cli("start", "--backend", "claude", "--json", prompt=b"valid")
        assert cli.returncode == 1
        handle = await mcp.start(backend="claude", task="valid")
        remote = (await mcp.terminal(handle))["result"]["structuredContent"]
        local = json.loads(cli.stdout)
        assert local["error"] == remote["error"]
        assert remote["error"]["field"] == "artifacts"
        assert remote["error"]["category"] == "incomplete"
        assert remote["response"] is None and remote["session_id"]
        assert json.loads(remote["error"]["raw_output"]) == {
            "answer": "no artifacts field"
        }
        assert launches.read_text() == "started\nstarted\n"
        text = worker_cli("start", "--backend", "claude", prompt=b"valid")
        assert text.returncode == 1
        assert text.stdout == b"failed\n"
        raw_output = local["error"]["raw_output"]
        raw_line = raw_output if raw_output.endswith("\n") else raw_output + "\n"
        assert text.stderr == b"Backend: Claude Code\n" + cli.stderr + raw_line.encode()


@pytest.mark.asyncio
async def test_unknown_round_fields_use_shared_diagnostic_after_tasks_negotiation(
    fixture_env, fixture_entry, worker_cli, monkeypatch
):
    launches = fixture_env / "launches"
    monkeypatch.setenv("FIXTURE_LAUNCH_LOG", str(launches))
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        for field, value in (
            ("response_schema", {"type": "string"}),
            ("extra_option", "unpublished-fixture-value"),
        ):
            worker_request = {"task": "valid", field: value}
            cli = worker_cli(
                "start",
                "--backend",
                "claude",
                "--input-format",
                "json",
                "--json",
                prompt=json.dumps(worker_request).encode(),
            )
            assert cli.returncode == 2
            start_args = {"backend": "claude", **worker_request}
            for tool, args in (
                ("start", start_args),
                (
                    "resume",
                    {
                        **start_args,
                        "session_id": "7bd743e7-c4a3-425c-9d0d-87cf5f6737a0",
                        "workspace": str(fixture_env),
                    },
                ),
            ):
                refused = await mcp.request(
                    "tools/call", {"name": tool, "arguments": args}, modern=False
                )
                assert refused["error"]["code"] == -32021
                handle = await mcp.call_task(tool, **args)
                terminal = await mcp.terminal(handle)
                result = terminal["result"]["structuredContent"]
                assert result == json.loads(cli.stdout)
                assert result["error"]["code"] == "invalid_input"
                assert result["error"]["field"] == field
                assert "value" not in result["error"]
                assert "unpublished-fixture-value" not in json.dumps(terminal)
    assert not launches.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("message", "code"),
    [
        ("API Error: 401 Unauthorized api_key=fixture-secret", "authentication_failed"),
        ("authentication service connection lost", "worker_failed"),
    ],
)
async def test_native_error_precedes_response_validation(
    fixture_env, fixture_entry, worker_cli, monkeypatch, message, code
):
    monkeypatch.setenv("FIXTURE_NATIVE_FAILURE", message)
    cli = worker_cli("start", "--backend", "claude", "--json", prompt=b"example")
    assert cli.returncode == 1
    result = json.loads(cli.stdout)
    assert result["metadata"]["exit_code"] == 1
    assert result["response"] is None
    assert result["error"]["code"] == code
    assert result["error"]["category"] == "execution_failed"
    assert result["error"]["detail"] == message.replace("fixture-secret", "[redacted]")
    assert b"fixture-secret" not in cli.stderr
    assert b"Check" in cli.stderr or b"Have the user" in cli.stderr
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        handle = await mcp.start(backend="claude", task="example")
        remote = (await mcp.terminal(handle))["result"]["structuredContent"]
    assert result["error"]["host"] == "cli"
    assert remote["error"] == result["error"] | {"host": "mcp"}
    assert remote["response"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode",
    (
        "native_error",
        "wrapped_diagnostic",
        "echoed_diagnostic",
        "mixed",
        "partial",
        "success",
    ),
)
async def test_public_entries_redact_native_error_result_only(
    fixture_env, fixture_entry, worker_cli, monkeypatch, mode
):
    secret = "review-fixture-only"
    message = f"API Error: 401 api_key={secret}"
    content = "Example text with api_key=literal-in-answer 🌱\n"
    detail = message
    if mode in ("wrapped_diagnostic", "mixed", "echoed_diagnostic"):
        secret = "review-fake-marker"
        detail = "API Error: 401 Error response"
        message = f"Failed to authenticate. {detail} api_key={secret}"
        if mode == "mixed":
            message = content + message + "\r\n" + content
        elif mode == "echoed_diagnostic":
            detail = "Harness terminated during generation"
            message = f"With api_key={secret}, the result was: {detail}."
    if mode == "success":
        monkeypatch.setenv(
            "FIXTURE_CANDIDATE", json.dumps({"answer": content, "artifacts": []})
        )
    else:
        native_result = {"result": message}
        if mode in ("wrapped_diagnostic", "mixed", "echoed_diagnostic"):
            native_result["errors"] = [detail]
        if mode == "partial":
            native_result = {"result": content, "errors": [message]}
        monkeypatch.setenv("FIXTURE_NATIVE_RESULT", json.dumps(native_result))

    expected = (
        message.replace(secret, "[redacted]")
        if mode not in ("partial", "success")
        else content
    )
    options = ("start", "--backend", "claude")
    cli = worker_cli(*options, "--json", prompt=b"example")
    text = worker_cli(*options, prompt=b"example")
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        handle = await mcp.start(backend="claude", task="example")
        terminal = await mcp.terminal(handle)
    assert secret.encode() not in cli.stdout + cli.stderr + text.stdout + text.stderr
    assert secret not in json.dumps(terminal)

    local = json.loads(cli.stdout)
    remote = terminal["result"]["structuredContent"]
    if mode == "success":
        assert cli.returncode == text.returncode == 0
        assert text.stdout.decode() == expected.rstrip("\n") + "\n"
        assert (
            local["response"]
            == remote["response"]
            == {
                "answer": content,
                "artifacts": [],
            }
        )
    else:
        assert cli.returncode == text.returncode == 1
        assert text.stdout == b"failed\n"
        expected_raw = None if mode == "native_error" else expected
        if expected_raw is None:
            assert text.stderr == b"Backend: Claude Code\n" + cli.stderr
        else:
            raw_line = (
                expected_raw if expected_raw.endswith("\n") else expected_raw + "\n"
            )
            assert (
                text.stderr
                == b"Backend: Claude Code\n" + cli.stderr + raw_line.encode()
            )
        for result in (local, remote):
            assert result["response"] is None
            assert result["error"]["raw_output"] == expected_raw
            assert result["error"]["code"] == (
                "worker_failed"
                if mode == "echoed_diagnostic"
                else "authentication_failed"
            )
            assert result["error"]["detail"] == detail.replace(secret, "[redacted]")


@pytest.mark.asyncio
@pytest.mark.parametrize("newline", ("\n", "\r\n"), ids=("lf", "crlf"))
@pytest.mark.parametrize("source", ("string_error", "error_record", "both"))
async def test_claude_diagnostic_credential_continuations_at_public_entries(
    fixture_env, fixture_entry, worker_cli, monkeypatch, newline, source
):
    marker = "review-fake-marker"
    payload: dict[str, object]
    if source == "string_error":
        detail = "API Error: 401 Error response"
        lines = [f"Failed to authenticate. {detail}", f"api_key={marker}"]
        payload = {"errors": [detail]}
    else:
        native_error = {"status": 401, "message": "Request was rejected by the model"}
        detail = f"status: 401\n{native_error['message']}"
        lines = [
            "Partial work 🌱",
            f"Provider said: {native_error['message']}",
            f"  api_key={marker}-first",
            f'{{"access_token": "{marker}-second"}}',
            "The following is a literal example in the answer.",
            "api_key=keep-this-example",
        ]
        if source == "error_record":
            payload = {"errors": [native_error]}
        else:
            note = "Native request failed"
            payload = {"errors": [note], "error": native_error}
            detail = f"{note}\n{detail}"
    response = newline.join(lines)
    payload["result"] = response
    monkeypatch.setenv("FIXTURE_NATIVE_RESULT", json.dumps(payload))

    options = ("start", "--backend", "claude")
    cli = worker_cli(*options, "--json", prompt=b"hello")
    text = worker_cli(*options, prompt=b"hello")
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        task = await mcp.start(backend="claude", task="hello")
        terminal = await mcp.terminal(task)

    assert cli.returncode == text.returncode == 1
    assert marker.encode() not in cli.stdout + cli.stderr + text.stdout + text.stderr
    assert marker not in json.dumps(terminal)
    expected = response
    if source == "string_error":
        expected = expected.replace(marker, "[redacted]")
    else:
        expected = expected.replace(f"{marker}-first", "[redacted]")
        expected = expected.replace(f'"{marker}-second"', "[redacted]")
    for result in (json.loads(cli.stdout), terminal["result"]["structuredContent"]):
        assert result["error"]["code"] == "authentication_failed"
        assert result["error"]["detail"] == detail
        assert result["error"]["raw_output"] == expected
        assert result["response"] is None
    assert text.stdout == b"failed\n"
    assert text.stderr == (
        b"Backend: Claude Code\n" + cli.stderr + (expected + "\n").encode()
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("layout", ("headers", "separated"))
@pytest.mark.parametrize("failed", (True, False), ids=("failure", "success"))
async def test_public_response_authorization_header_redaction(
    fixture_env, fixture_entry, worker_cli, monkeypatch, layout, failed
):
    detail = "API Error: 401 Unauthorized"
    credential = "Bearer review-synthetic-only"
    if layout == "headers":
        response = f"{detail}\nRequest headers:\nAuthorization: {credential}"
    else:
        response = "\r\n".join(
            [
                "Partial work 🌱",
                detail,
                "",
                "Request headers:",
                "X-Request-ID: keep-request-id",
                " ",
                f"\taUtHoRiZaTiOn:\t{credential}\t ",
                "",
                "Continue with the non-sensitive output.",
            ]
        )
    expected = response
    if failed:
        expected = response.replace(credential, "[redacted]")
        monkeypatch.setenv(
            "FIXTURE_NATIVE_RESULT",
            json.dumps({"result": response, "errors": [detail]}),
        )
    else:
        monkeypatch.setenv(
            "FIXTURE_CANDIDATE", json.dumps({"answer": response, "artifacts": []})
        )

    args = ("start", "--backend", "claude")
    cli = worker_cli(*args, "--json", prompt=b"review")
    text = worker_cli(*args, prompt=b"review")
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        handle = await mcp.start(backend="claude", task="review")
        terminal = await mcp.terminal(handle)

    assert cli.returncode == text.returncode == int(failed)
    if failed:
        assert text.stdout == b"failed\n"
        assert text.stderr == (
            b"Backend: Claude Code\n" + cli.stderr + (expected + "\n").encode()
        )
    else:
        assert text.stdout == (expected + "\n").encode()
    for result in (json.loads(cli.stdout), terminal["result"]["structuredContent"]):
        if failed:
            assert result["response"] is None
            assert result["error"]["code"] == "authentication_failed"
            assert result["error"]["detail"] == detail
            assert result["error"]["raw_output"] == expected
        else:
            assert result["response"] == {
                "answer": response,
                "artifacts": [],
            }
    if failed:
        marker = "review-synthetic-only"
        assert marker.encode() not in cli.stdout + cli.stderr + text.stderr
        assert marker not in json.dumps(terminal)


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ("start", "resume"))
@pytest.mark.parametrize("native_failure", (False, True))
async def test_public_entries_reject_unusable_native_binding(
    fixture_env, fixture_entry, worker_cli, monkeypatch, operation, native_failure
):
    options = [operation, "--backend", "claude", "--json"]
    arguments = {"backend": "claude", "task": "example"}
    if operation == "resume":
        first = worker_cli("start", "--backend", "claude", "--json", prompt=b"first")
        assert first.returncode == 0
        binding = json.loads(first.stdout)
        session, workspace = binding["session_id"], binding["workspace"]
        options.extend(("--session-id", session, "--workspace", workspace))
        arguments.update(session_id=session, workspace=workspace)
    monkeypatch.setenv("FIXTURE_RESULT_SESSION", "invalid-binding")
    message = "API Error: 401 api_key=review-fixture-only"
    if native_failure:
        monkeypatch.setenv("FIXTURE_NATIVE_RESULT", json.dumps({"result": message}))
    cli = worker_cli(*options, prompt=b"example")
    assert cli.returncode == 1
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        handle = await mcp.call_task(operation, **arguments)
        remote = (await mcp.terminal(handle))["result"]["structuredContent"]
    for result in (json.loads(cli.stdout), remote):
        assert result["status"] == "failed"
        assert result["session_id"] is None
        assert result["response"] is None
        assert result["metadata"]["exit_code"] == int(native_failure)
        if native_failure:
            assert result["error"]["code"] == "authentication_failed"
            assert result["error"]["detail"] == message.replace(
                "review-fixture-only", "[redacted]"
            )
        else:
            assert result["error"]["code"] == "session_unavailable"
            assert result["error"]["field"] == "session_id"


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ("warning", "error", "success"))
async def test_public_entries_composite_redaction_contract(
    fixture_env, fixture_entry, worker_cli, monkeypatch, mode
):
    composite = (
        "curl -u demo:EXAMPLE_ONE "
        '"https://demo:EXAMPLE_TWO@svc.test/a?page=2&access_token=EXAMPLE_THREE" '
        '--password "EXAMPLE FOUR" --max-tokens 100'
    )
    expected = (
        "curl -u [redacted] "
        '"https://[redacted]@svc.test/a?page=2&access_token=[redacted]" '
        "--password [redacted] --max-tokens 100"
    )
    secrets = ("EXAMPLE_ONE", "EXAMPLE_TWO", "EXAMPLE_THREE", "EXAMPLE FOUR")
    partial_raw = "Partial output before failure\n"

    if mode == "warning":
        monkeypatch.setenv(
            "FIXTURE_PERMISSION_DENIAL",
            json.dumps(
                [
                    {
                        "tool_name": "Bash",
                        "tool_use_id": "call-redact",
                        "tool_input": {"command": composite},
                        "reason": "Fixture policy denied Bash.",
                    }
                ]
            ),
        )
        monkeypatch.setenv(
            "FIXTURE_CANDIDATE",
            json.dumps({"answer": "Completed with warning.", "artifacts": []}),
        )
    elif mode == "error":
        monkeypatch.setenv(
            "FIXTURE_NATIVE_RESULT",
            json.dumps({"errors": [composite], "result": partial_raw}),
        )
    else:
        monkeypatch.setenv(
            "FIXTURE_CANDIDATE",
            json.dumps({"answer": composite, "artifacts": []}),
        )

    args = ("start", "--backend", "claude")
    cli = worker_cli(*args, "--json", prompt=b"composite")
    text = worker_cli(*args, prompt=b"composite")
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        handle = await mcp.start(backend="claude", task="composite")
        terminal = await mcp.terminal(handle)

    local = json.loads(cli.stdout)
    remote = terminal["result"]["structuredContent"]
    if mode == "success":
        assert cli.returncode == text.returncode == 0
        assert text.stdout.decode() == composite + "\n"
        assert (
            local["response"]
            == remote["response"]
            == {"answer": composite, "artifacts": []}
        )
        return

    combined_bytes = cli.stdout + cli.stderr + text.stdout + text.stderr
    terminal_json = json.dumps(terminal)
    for secret in secrets:
        assert secret.encode() not in combined_bytes
        assert secret not in terminal_json

    if mode == "warning":
        assert cli.returncode == text.returncode == 0
        expected_detail = "\n".join(
            [
                f"Requested command: {expected}",
                "Harness reason: Fixture policy denied Bash.",
                "Tool call ID: call-redact",
            ]
        )
        assert expected in " ".join(cli.stderr.decode().split())
        assert expected in " ".join(text.stderr.decode().split())
        for result in (local, remote):
            assert result["status"] == "completed"
            assert result["warnings"][0]["detail"] == expected_detail
            assert result["response"] == {
                "answer": "Completed with warning.",
                "artifacts": [],
            }
    else:
        assert cli.returncode == text.returncode == 1
        assert text.stdout == b"failed\n"
        assert expected in " ".join(cli.stderr.decode().split())
        assert (
            text.stderr == b"Backend: Claude Code\n" + cli.stderr + partial_raw.encode()
        )
        for result in (local, remote):
            assert result["status"] == "failed"
            assert result["response"] is None
            assert result["error"]["detail"] == expected
            assert result["error"]["raw_output"] == partial_raw
