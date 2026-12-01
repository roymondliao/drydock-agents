import json

import pytest

from drydock_agents.adapters.claude import ClaudeAdapter
from drydock_agents.core.adapter import Output
from drydock_agents.core.schemas import Status, TaskResult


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
        },
    }
    outcome = adapter.parse(output(payload), task)
    assert outcome.response == response
    assert outcome.session_id == session
    assert outcome.usage is not None
    assert outcome.usage["usage"]["input_tokens"] == 2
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


@pytest.mark.parametrize("web", [False, True])
def test_native_command_requests_tools_without_replacing_policy(task, tmp_path, web):
    task.web = web
    task.model = "future-native-model"
    task.effort = "future-native-effort"
    command, settings = ClaudeAdapter().command(task, tmp_path)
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
