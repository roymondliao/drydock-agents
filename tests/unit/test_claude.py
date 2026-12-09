import json
from pathlib import Path

import pytest

from drydock_agents.adapters.claude import ClaudeAdapter
from drydock_agents.core.adapter import Output
from drydock_agents.core.errors import WorkerError
from drydock_agents.core.schemas import (
    Status,
    TaskResult,
    Usage,
    UsageCounts,
    WorkspaceAccess,
)


@pytest.fixture
def task():
    return TaskResult(
        status=Status.PREPARING,
        backend="claude",
        executable="/fake/claude",
        version="2.1.332",
        model="claude-sonnet-4-6",
        effort="medium",
        web=False,
        timeout_s=900,
        host="test",
    )


def output(data, returncode=0):
    return Output(json.dumps(data, ensure_ascii=False).encode(), b"", returncode)


@pytest.mark.parametrize(
    ("worktree", "argument", "field"),
    [
        ("/project*", "safe", "worktree"),
        ("/project[ab]", "safe", "worktree"),
        ("/project),Bash(*)", "safe", "worktree"),
        ("/project", "*", "test_argv[1]"),
        ("/project", "a && b", "test_argv[1]"),
        ("/project", "$(echo)", "test_argv[1]"),
        ("/project", "test:*", "test_argv[1]"),
        ("/project", "line\nbreak", "test_argv[1]"),
    ],
)
def test_workspace_rules_reject_permission_metacharacters(
    task, worktree, argument, field
):
    with pytest.raises(WorkerError) as rejected:
        ClaudeAdapter().command(
            task,
            Path("/private"),
            workspace_access=WorkspaceAccess(
                worktree=worktree, test_argv=["pytest", argument]
            ),
        )
    assert rejected.value.error.code == "workspace_access_unsupported"
    assert rejected.value.error.field == f"workspace_access.{field}"


def test_native_json_preserves_full_response_and_session_errors(task):
    adapter = ClaudeAdapter()
    response = "\n甲 🌱\r\n\n乙　\n "
    session = "7bd743e7-c4a3-425c-9d0d-87cf5f6737a0"
    payload = {
        "type": "result",
        "subtype": "success",
        "result": response,
        "session_id": session.upper(),
        "usage": {
            "input_tokens": 2,
            "cache_creation_input_tokens": 3,
            "cache_read_input_tokens": 5,
            "output_tokens": 7,
        },
    }
    outcome = adapter.parse(output(payload), task)
    assert outcome.response == response
    assert outcome.session_id == session
    assert outcome.usage == Usage(
        round=UsageCounts(input_tokens=10, cached_input_tokens=5, output_tokens=7)
    )
    absent = adapter.parse(output({**payload, "session_id": None}), task)
    assert absent.response == response
    assert absent.error is not None
    assert absent.error.code == "session_unavailable"
    invalid = adapter.parse(Output(b"{broken", b"details", 0), task)
    assert invalid.error is not None
    assert invalid.error.code == "worker_output_invalid"
    rejected = adapter.parse(
        output(
            {
                "type": "result",
                "subtype": "error_during_execution",
                "errors": ["No access to model Sonnet"],
            },
            1,
        ),
        task,
    )
    assert rejected.error is not None
    assert rejected.error.code == "model_unavailable"
    assert rejected.error.detail == "No access to model Sonnet"
    assert task.model is not None and task.model in rejected.error.message
    assert rejected.error.remedy


@pytest.mark.parametrize("tool", ("Write", "Edit"))
def test_native_file_denial_keeps_requested_path(task, tool):
    outcome = ClaudeAdapter().parse(
        output(
            {
                "type": "result",
                "subtype": "success",
                "session_id": "7bd743e7-c4a3-425c-9d0d-87cf5f6737a0",
                "permission_denials": [
                    {
                        "tool_name": tool,
                        "tool_use_id": "toolu_file",
                        "tool_input": {"file_path": "/repo with spaces/file.py"},
                        "reason": "Path is outside the allowed working directories",
                    }
                ],
            }
        ),
        task,
    )
    (warning,) = outcome.warnings
    assert warning.code == "tool_permission_denied"
    assert warning.detail == (
        "Requested path: /repo with spaces/file.py\n"
        "Harness reason: Path is outside the allowed working directories\n"
        "Tool call ID: toolu_file"
    )


@pytest.mark.parametrize("web", [False, True])
@pytest.mark.parametrize("resume", [False, True])
def test_native_command_requests_tools_without_replacing_policy(
    task, tmp_path, web, resume
):
    task.web = web
    task.model = "future-native-model"
    task.effort = "future-native-effort"
    session = "7bd743e7-c4a3-425c-9d0d-87cf5f6737a0"
    command, settings = ClaudeAdapter().command(
        task, tmp_path, session_id=session if resume else None
    )
    assert command.cwd == tmp_path
    assert command.env_overrides == {"DRY_WORKER_DEPTH": "1"}
    assert command.argv[:4] == (task.executable, "-p", "--output-format", "json")
    flags = command.argv[4:]
    assert {
        "--safe-mode",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--no-chrome",
    }.issubset(flags)
    assert not {
        "--bare",
        "--setting-sources",
        "--restricted",
        "--permission-mode",
        "--dangerously-skip-permissions",
        "--no-session-persistence",
    }.intersection(flags)
    overlay = json.loads(flags[flags.index("--settings") + 1])
    assert overlay == {
        "autoMemoryEnabled": False,
        "claudeMdExcludes": [
            "**/CLAUDE.md",
            "**/CLAUDE.local.md",
            "**/.claude/CLAUDE.md",
            "**/.claude/CLAUDE.local.md",
            "**/.claude/rules/**",
        ],
        "disableClaudeAiConnectors": True,
        "enableArtifact": False,
        "pluginConfigs": {
            "cc-plugin-agents-md@builtin": {
                "options": {"instructionFiles": "managed-only"}
            }
        },
        "syncClaudeAiPlugins": False,
        "syncClaudeAiSkills": False,
    }
    tools = flags[flags.index("--tools") + 1].split(",")
    assert tools == ["Read", "Grep", "Glob", "Edit", "Write", "Bash"] + (
        ["WebFetch", "WebSearch"] if web else []
    )
    assert settings == {
        "policy": "native",
        "context_filter": "partial",
        "requested_tools": tools,
        "web": web,
    }
    assert flags[flags.index("--model") + 1] == task.model
    if resume:
        assert flags[flags.index("--model") - 2 : flags.index("--model")] == (
            "--resume",
            session,
        )
    else:
        assert "--resume" not in flags
    assert flags[flags.index("--effort") + 1] == task.effort
    allowed = flags[flags.index("--allowedTools") + 1 : flags.index("--effort")]
    assert allowed == ("Edit(/**)",) + (
        ("WebFetch", "WebSearch", "Bash(curl *)", "Bash(wget *)") if web else ()
    )
    task.effort = "backend_default"
    assert "--effort" not in ClaudeAdapter().command(task, tmp_path)[0].argv


@pytest.mark.parametrize("model", [None, "my-model"])
@pytest.mark.parametrize("effort", ["backend_default", "high"])
def test_native_defaults_and_independent_overrides(task, tmp_path, model, effort):
    task.model, task.effort = model, effort
    argv = ClaudeAdapter().command(task, tmp_path)[0].argv
    assert ("--model" in argv) == (model is not None)
    assert ("--effort" in argv) == (effort != "backend_default")
    if model is not None:
        assert argv[argv.index("--model") + 1] == model
    if effort != "backend_default":
        assert argv[argv.index("--effort") + 1] == effort


@pytest.mark.parametrize(
    ("message", "code"),
    [
        ("Not logged in · Please run /login", "authentication_failed"),
        ("Invalid effort level: extreme", "unsupported_effort"),
        ("Cannot start sandbox: Operation not permitted", "isolation_unavailable"),
    ],
)
def test_preserves_native_start_errors(task, message, code):
    outcome = ClaudeAdapter().parse(Output(b"", message.encode(), 1), task)
    assert outcome.error is not None
    assert outcome.error.code == code
    assert outcome.error.detail == message


@pytest.mark.parametrize("resume", (False, True))
def test_missing_session_is_reported_only_when_resuming(task, resume):
    message = "No conversation found with session ID: fixture-session"
    native = Output(b"", message.encode(), 1)
    outcome = ClaudeAdapter().parse(native, task, resume=resume)
    assert outcome.error is not None
    assert outcome.error.code == ("session_unavailable" if resume else "worker_failed")
    assert outcome.error.detail == message


def test_plain_stdout_wrapped_401_preserves_diagnosis(task):
    message = (
        "Failed to authenticate. API Error: 401 Error response api_key=fixture-only"
    )
    result = ClaudeAdapter().parse(Output(message.encode(), b"", 1), task)
    assert result.error is not None
    assert result.error.code == "authentication_failed"
    assert result.response == message.replace("fixture-only", "[redacted]")


def test_truncated_json_quoting_api_error_is_partial_output(task):
    partial = '{"type":"result","result":"Example: API Error: 401'
    result = ClaudeAdapter().parse(Output(partial.encode(), b"", -9), task)
    assert result.error is not None
    assert result.error.code == "worker_output_invalid"
    assert result.response == partial


@pytest.mark.parametrize("newline", ("\n", "\r\n"), ids=("lf", "crlf"))
def test_mixed_failure_redacts_diagnostic_block_only_until_narrative(task, newline):
    detail = "API Error: 401 Error response"
    lines = [
        "Lead-in with --password keep-before-diagnostic",
        f"Failed to authenticate. {detail}",
        "  X-API-Key: EXAMPLE_KEY",
        "  MYTOKEN=EXAMPLE_ENV",
        '{"client_secret": "EXAMPLE_JSON"}',
        "Narrative line ends the diagnostic block.",
        'client --password "EXAMPLE LITERAL" --max-tokens 100',
    ]
    payload = {
        "type": "result",
        "subtype": "error_during_execution",
        "errors": [detail],
        "result": newline.join(lines),
    }
    outcome = ClaudeAdapter().parse(Output(json.dumps(payload).encode(), b"", 1), task)
    assert outcome.error is not None
    assert outcome.response == newline.join(
        [
            "Lead-in with --password keep-before-diagnostic",
            f"Failed to authenticate. {detail}",
            "  X-API-Key: [redacted]",
            "  MYTOKEN=[redacted]",
            '{"client_secret": [redacted]}',
            "Narrative line ends the diagnostic block.",
            'client --password "EXAMPLE LITERAL" --max-tokens 100',
        ]
    )


def test_failure_without_independent_diagnostic_falls_back_to_full_redaction(task):
    raw = (
        'curl -u demo:EXAMPLE_ONE "https://demo:EXAMPLE_TWO@svc.test/a?page=2&access_token=EXAMPLE_THREE" '
        '--password "EXAMPLE FOUR" --max-tokens 100'
    )
    payload = {
        "type": "result",
        "subtype": "error_during_execution",
        "result": raw,
    }
    outcome = ClaudeAdapter().parse(Output(json.dumps(payload).encode(), b"", 1), task)
    assert outcome.error is not None
    assert outcome.response == (
        'curl -u [redacted] "https://[redacted]@svc.test/a?page=2&access_token=[redacted]" '
        "--password [redacted] --max-tokens 100"
    )


def test_unparseable_output_redacts_matching_diagnostic_and_preserves_partial(task):
    diagnostic_line = 'client --password "EXAMPLE TWO" --max-tokens 100'
    matched = ClaudeAdapter().parse(
        Output(diagnostic_line.encode(), diagnostic_line.encode(), 1), task
    )
    assert matched.error is not None
    assert matched.response == "client --password [redacted] --max-tokens 100"

    partial = 'Partial unparseable output --password "EXAMPLE TWO"'
    unmatched = ClaudeAdapter().parse(
        Output(partial.encode(), b"Different stderr failure", 1), task
    )
    assert unmatched.error is not None
    assert unmatched.error.code == "worker_output_invalid"
    assert unmatched.response == partial
