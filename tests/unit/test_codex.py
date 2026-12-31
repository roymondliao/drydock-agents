import json
from pathlib import Path

import pytest

from drydock_agents.adapters.codex import CodexAdapter, adapter
from drydock_agents.core.adapter import Output
from drydock_agents.core.schemas import (
    Status,
    TaskResult,
    Usage,
    UsageCounts,
    response_schema,
)

THREAD = "01a220a1-015e-79e1-a074-359fc76acf21"
STARTED = {"type": "thread.started", "thread_id": THREAD}
COMPLETED = {
    "type": "turn.completed",
    "usage": {"input_tokens": 25, "cached_input_tokens": 10, "output_tokens": 9},
}
RECONNECT = {"type": "error", "message": "Reconnecting... 1/2"}


@pytest.fixture
def task():
    return TaskResult(
        status=Status.RUNNING,
        backend="codex",
        executable="/fixture/codex",
        effort="backend_default",
        web=False,
        timeout_s=900,
        host="fixture",
    )


def message(text, item_id="1"):
    return {
        "type": "item.completed",
        "item": {"id": item_id, "type": "agent_message", "text": text},
    }


def output(*events, exit_code=0, stderr=b""):
    return Output(
        b"\n".join(json.dumps(event, ensure_ascii=False).encode() for event in events),
        stderr,
        exit_code,
    )


def test_codex_valid_final_turn_preserves_recoverable_stream_error(task):
    result = CodexAdapter().parse(
        output(
            STARTED,
            RECONNECT,
            message("第一段 🌐"),
            message('{"answer":"RECOVERY_OK","artifacts":[]}', "2"),
            COMPLETED,
        ),
        task,
    )
    assert result.error is None
    assert result.session_id == THREAD
    assert (
        result.response
        == result.candidate_response
        == '{"answer":"RECOVERY_OK","artifacts":[]}'
    )
    assert result.usage == Usage(
        session=UsageCounts(input_tokens=25, cached_input_tokens=10, output_tokens=9)
    )
    assert len(result.warnings) == 1
    assert result.warnings[0].severity == "warning"
    assert result.warnings[0].detail == RECONNECT["message"]
    assert result.warnings[0].code == "worker_warning"
    assert "completed successfully" in result.warnings[0].message
    assert "Use the returned response" in result.warnings[0].remedy


def test_codex_generic_warning_points_to_json_detail(task):
    warning = {"type": "warning", "message": "Native metadata warning"}
    result = CodexAdapter().parse(
        output(STARTED, warning, message("OK"), COMPLETED), task
    )
    assert result.error is None
    (notice,) = result.warnings
    assert notice.code == "worker_warning"
    assert notice.detail == warning["message"]
    assert "warnings[].detail" in notice.remedy


def test_codex_uses_last_turn_completed_usage(task):
    second = {
        "type": "turn.completed",
        "usage": {"input_tokens": 60, "cached_input_tokens": 40, "output_tokens": 12},
    }
    result = CodexAdapter().parse(
        output(STARTED, COMPLETED, message("OK"), second), task
    )
    assert result.usage == Usage(
        session=UsageCounts(input_tokens=60, cached_input_tokens=40, output_tokens=12)
    )

    cleared = CodexAdapter().parse(
        output(STARTED, COMPLETED, message("OK"), {"type": "turn.completed"}), task
    )
    assert cleared.usage is None


# The command events below have the shape Codex 0.174.0 emits.
SLOW = "/bin/zsh -lc 'python3 slow.py'"
BIND_FAILURE = (
    "collected item 0\n"
    "collected item 1\n"
    "Traceback (most recent call last):\n"
    '  File "/workspace/slow.py", line 8, in <module>\n'
    '    probe.bind(("127.0.0.1", 0))\n'
    "PermissionError: [Errno 1] Operation not permitted\n"
)


def command(item_id="1", event="item.completed", **fields):
    item = {
        "id": item_id,
        "type": "command_execution",
        "command": "/bin/zsh -lc 'pytest -q'",
        "aggregated_output": "",
        "exit_code": 1,
        "status": "failed",
    }
    return {"type": event, "item": item | fields}


def parse_commands(task, *events):
    return CodexAdapter().parse(
        output(STARTED, *events, message("OK"), COMPLETED), task
    )


def test_codex_reports_sandbox_failure_with_command_and_evidence(task):
    result = parse_commands(
        task,
        command(
            event="item.started", command=SLOW, exit_code=None, status="in_progress"
        ),
        command(command=SLOW, aggregated_output=BIND_FAILURE),
        command(
            "2",
            command="/bin/zsh -lc 'no-such-binary --version'",
            aggregated_output="zsh:1: command not found: no-such-binary\n",
            exit_code=127,
        ),
        command(
            "3",
            command="/bin/zsh -lc ls",
            aggregated_output="Failed to create unified exec process: "
            "No such file or directory (os error 2)",
            exit_code=-1,
        ),
    )
    (warning,) = result.warnings
    assert warning.code == "sandbox_error"
    assert warning.severity == "warning"
    assert warning.detail == (
        f"{SLOW}\nPermissionError: [Errno 1] Operation not permitted"
    )


def test_codex_reports_command_that_was_not_started(task):
    result = parse_commands(
        task,
        command(command=SLOW, aggregated_output=BIND_FAILURE),
        command(
            "2",
            event="item.started",
            command=SLOW,
            exit_code=None,
            status="in_progress",
        ),
        command("2", command=SLOW, exit_code=None),
        command(
            "3",
            command="/bin/zsh -lc 'python3 -c \"print(1)\"'",
            aggregated_output="1\n",
            exit_code=0,
            status="completed",
        ),
    )
    sandbox, denied = result.warnings
    assert sandbox.code == "sandbox_error"
    assert denied.code == "tool_permission_denied"
    heading, reason = (denied.detail or "").splitlines()
    assert heading == SLOW
    assert "did not start this command" in reason


def test_codex_sandbox_warning_keeps_five_distinct_lines(task):
    lines = [
        f"E PermissionError: Operation not permitted: '/tmp/as-{index}'"
        for index in range(8)
    ]
    text = "\n".join(["collected 400 items", lines[0], *lines, "1 failed"])
    result = parse_commands(task, command(aggregated_output=text))
    (warning,) = result.warnings
    assert warning.detail == "\n".join(["/bin/zsh -lc 'pytest -q'", *lines[:5]])


def test_codex_sandbox_warning_limits_line_length(task):
    text = "x" * 400 + " permission denied"
    result = parse_commands(task, command(aggregated_output=text))
    (warning,) = result.warnings
    assert warning.detail == "/bin/zsh -lc 'pytest -q'\n" + "x" * 300


@pytest.mark.parametrize(
    "fields",
    [
        {
            "exit_code": 0,
            "status": "completed",
            "aggregated_output": "permission denied",
        },
        {"exit_code": 127, "aggregated_output": "zsh:1: command not found: tool"},
        {"exit_code": -1, "aggregated_output": "Failed to create unified exec process"},
        {"exit_code": None, "status": "in_progress"},
        {"exit_code": None, "status": "completed"},
        {"exit_code": None, "aggregated_output": "partial output"},
        {"exit_code": True, "aggregated_output": "permission denied"},
    ],
)
def test_codex_ignores_commands_without_a_reportable_failure(task, fields):
    assert parse_commands(task, command(**fields)).warnings == ()


def test_codex_reports_command_warnings_once_and_only_when_completed(task):
    failed = command(aggregated_output="bind: Operation not permitted")
    rejected = command("2", exit_code=None)
    result = parse_commands(
        task,
        command(event="item.started", aggregated_output="permission denied"),
        command(event="item.updated", aggregated_output="permission denied"),
        failed,
        failed,
        rejected,
        rejected,
    )
    assert [warning.code for warning in result.warnings] == [
        "sandbox_error",
        "tool_permission_denied",
    ]


def test_codex_command_warning_without_command_text(task):
    event = command(aggregated_output="touch: /a/probe: Operation not permitted")
    del event["item"]["command"]
    (warning,) = parse_commands(task, event).warnings
    assert warning.detail == (
        "command_execution\ntouch: /a/probe: Operation not permitted"
    )


def test_codex_never_uses_commentary_or_updates_as_candidate(task):
    commentary = message('{"answer":"draft","artifacts":[]}')
    commentary["item"]["phase"] = "commentary"
    update = message('{"answer":"streaming","artifacts":[]}', "2")
    update["type"] = "item.updated"
    partial = CodexAdapter().parse(output(STARTED, commentary, update, COMPLETED), task)
    assert partial.candidate_response is None
    assert partial.response and "draft" in partial.response

    final = message('{"answer":"final","artifacts":[]}', "3")
    final["item"]["phase"] = "final_answer"
    result = CodexAdapter().parse(
        output(STARTED, final, commentary, update, message("unphased", "4"), COMPLETED),
        task,
    )
    assert result.candidate_response == final["item"]["text"] == result.response


@pytest.mark.parametrize(
    "exit_code, terminal",
    [
        (0, {"type": "turn.failed", "error": {"message": "terminal native failure"}}),
        (7, COMPLETED),
    ],
)
def test_codex_terminal_turn_failure_or_nonzero_exit(task, exit_code, terminal):
    result = CodexAdapter().parse(
        output(STARTED, RECONNECT, message("partial"), terminal, exit_code=exit_code),
        task,
    )
    assert result.error is not None and result.error.code == "worker_failed"
    assert result.response == "partial"
    assert result.session_id == THREAD


def test_codex_malformed_tail_and_no_id_are_visible(task):
    raw = output(STARTED, message("部分"))
    result = CodexAdapter().parse(
        Output(raw.stdout + b'\n{"unfinished":', b"", 0), task
    )
    assert result.error is not None and result.error.code == "worker_output_invalid"
    assert result.response == "部分"
    without_id = CodexAdapter().parse(output(message("部分"), COMPLETED), task)
    assert (
        without_id.error is not None and without_id.error.code == "session_unavailable"
    )


@pytest.mark.parametrize(
    "stderr, code",
    [
        (
            b"Error: no rollout found for thread id 000 (code -32600)",
            "session_unavailable",
        ),
        (b"HTTP 401 Unauthorized", "authentication_failed"),
        (
            b"[ReasoningEffortParam] [reasoning.effort] [invalid_enum_value] Invalid value",
            "unsupported_effort",
        ),
    ],
)
def test_codex_native_stderr_diagnostics(task, stderr, code):
    result = CodexAdapter().parse(output(exit_code=1, stderr=stderr), task)
    assert result.error is not None and result.error.code == code
    if code == "session_unavailable":
        assert "codex profile" in result.error.remedy
        assert "Claude" not in result.error.remedy


@pytest.mark.parametrize("web", (False, True))
def test_codex_command_has_round_settings_and_preserves_native_policy(
    task, tmp_path: Path, web
):
    adapter = CodexAdapter()
    task.web = web
    search = "live" if web else "disabled"
    initial, permissions = adapter.command(task, tmp_path)
    assert initial.argv[:4] == (
        "/fixture/codex",
        "exec",
        "--skip-git-repo-check",
        "--json",
    )
    assert f'web_search="{search}"' in initial.argv
    assert "project_doc_max_bytes=0" in initial.argv
    assert "features.hooks=false" in initial.argv
    assert "skills.include_instructions=false" in initial.argv
    assert not any(
        "sandbox" in arg or "approval" in arg or "model" in arg for arg in initial.argv
    )
    assert initial.env_overrides == {"DRY_WORKER_DEPTH": "1"}
    assert permissions["context_filter"] == "partial"
    assert "global_agents_instructions" in permissions["context_limitations"]

    resumed, resumed_permissions = adapter.command(
        task.model_copy(update={"model": "new-model", "effort": "high"}),
        tmp_path,
        session_id=THREAD,
    )
    assert resumed.argv[1:3] == ("exec", "resume")
    assert resumed.argv[-4:] == ("--model", "new-model", THREAD, "-")
    assert (
        initial.session_file
        == resumed.session_file
        == ("--output-schema", response_schema())
    )
    assert initial.session_file_index == -1
    assert resumed.session_file_index == -2
    assert (
        f'web_search="{search}"' in resumed.argv
        and 'model_reasoning_effort="high"' in resumed.argv
    )
    assert resumed.cwd == initial.cwd == tmp_path
    assert resumed.env_overrides == initial.env_overrides
    assert resumed_permissions == permissions
    assert permissions["web"] is web and permissions["web_search"] == search


@pytest.mark.asyncio
@pytest.mark.parametrize("version", ["0.178.0", "0.179.1", "0.180.0"])
@pytest.mark.parametrize(
    "model,effort,expected_model,expected_effort",
    [
        ("gpt-6.3-astra", "backend_default", "gpt-6.3-astra", "medium"),
        (None, "high", "profile-model", "high"),
        (None, "backend_default", "profile-model", "medium"),
    ],
)
async def test_resume_uses_profile_only_for_unset_fields(
    task, tmp_path, monkeypatch, version, model, effort, expected_model, expected_effort
):
    async def query(task, cwd, config_args, method, params):
        assert method == "config/read" and params["cwd"] == str(tmp_path)
        return {
            "result": {
                "config": {"model": "profile-model", "model_reasoning_effort": "medium"}
            }
        }

    monkeypatch.setattr(adapter, "query_app_server", query)
    task = task.model_copy(
        update={"version": version, "model": model, "effort": effort}
    )
    resolved = await adapter._resume_defaults(task, tmp_path, ())
    assert (resolved.model, resolved.effort) == (expected_model, expected_effort)
    assert (task.model, task.effort) == (model, effort)


@pytest.mark.asyncio
async def test_resume_without_profile_defaults_leaves_native_choice(
    task, tmp_path, monkeypatch
):
    async def query(*args):
        return {"result": {"config": {"model": None}}}

    monkeypatch.setattr(adapter, "query_app_server", query)
    task.version = "0.179.0"
    resolved = await adapter._resume_defaults(task, tmp_path, ())
    assert resolved.model is None and resolved.effort == "backend_default"
