import json
from pathlib import Path

import pytest

from drydock_agents.adapters.codex import CodexAdapter
from drydock_agents.core.adapter import Output
from drydock_agents.core.schemas import Status, TaskResult, response_schema

THREAD = "01a220a1-015e-79e1-a074-359fc76acf21"
STARTED = {"type": "thread.started", "thread_id": THREAD}
COMPLETED = {
    "type": "turn.completed",
    "usage": {"input_tokens": 25, "output_tokens": 9},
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
    assert result.usage == COMPLETED["usage"]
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


def test_codex_uses_path_from_native_command_execution_denial(task):
    detail = "touch: /previous checkout/probe: Operation not permitted"
    failed_command = {
        "type": "item.completed",
        "item": {
            "type": "command_execution",
            "exit_code": 1,
            "aggregated_output": detail,
        },
    }
    result = CodexAdapter().parse(
        output(STARTED, failed_command, message("OK"), COMPLETED), task
    )
    (warning,) = result.warnings
    assert warning.code == "tool_permission_denied"
    assert warning.detail == detail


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
