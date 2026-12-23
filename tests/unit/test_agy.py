import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from drydock_agents.adapters.agy import AgyAdapter, hooks as agy_hooks, workspace_access
from drydock_agents.adapters.agy.hooks import (
    HOOK_GROUP_NAME,
    hooks_path,
    install_web_hook,
    load_packaged_web_hook,
)
from drydock_agents.adapters.agy.workspace_access import _global_rules
from drydock_agents.core.adapter import Output
from drydock_agents.core.errors import WorkerError
from drydock_agents.core.execution import command_environment
from drydock_agents.core.schemas import (
    Status,
    TaskResult,
    Usage,
    UsageCounts,
    WorkspaceAccess,
    response_schema,
)

SESSION = "25b84070-2a4c-470e-a3d0-c616af370af5"
OTHER = "25b84070-2a4c-470e-a3d0-c616af370af6"
RESPONSE = "第一行 🌱\n\nSecond line\n"


def _task(**overrides):
    return TaskResult.model_validate(
        {
            "status": Status.RUNNING,
            "backend": "agy",
            "executable": "/test/agy",
            "effort": "backend_default",
            "web": False,
            "timeout_s": 900,
            "host": "cli",
        }
        | overrides
    )


def _init(session=SESSION):
    return {"event": "init", "conversation_id": session}


def _result(**overrides):
    return {
        "event": "result",
        "result": {
            "conversation_id": SESSION,
            "status": "SUCCESS",
            "response": RESPONSE,
            "usage": {"input_tokens": 100, "cache_read_tokens": 20, "output_tokens": 7},
            "num_turns": 2,
        }
        | overrides,
    }


def _output(*events, stderr=b"", returncode=0):
    return Output(
        "\n".join(json.dumps(event) for event in events).encode(), stderr, returncode
    )


@pytest.mark.parametrize("web", (False, True))
def test_agy_native_command_options_and_input(web):
    adapter = AgyAdapter()
    cwd = Path("/test/work")
    first, info = adapter.command(_task(web=web, model="new-model", effort="high"), cwd)
    expected_env = {"DRY_WORKER_DEPTH": "1", "DRY_WORKER_WEB": "1" if web else "0"}
    assert first.cwd == cwd
    assert first.env_overrides == expected_env
    assert "--disable-slash-commands" in first.argv
    assert "--input-format" in first.argv and "--output-format" in first.argv
    assert "-p" not in first.argv and "--sandbox" not in first.argv
    assert first.argv[-2:] == ("--model=new-model", "--effort=high")
    assert first.accept_input is None
    assert first.encode_input is not None
    assert json.loads(first.encode_input(RESPONSE)) == {
        "event": "user",
        "message": {"content": RESPONSE},
    }
    assert first.session_file is not None
    assert first.session_file[0] == "--settings"
    resumed, resumed_info = adapter.command(_task(web=web), cwd, session_id=SESSION)
    deny = ["mcp(*)"] if web else ["mcp(*)", "read_url(*)", "execute_url(*)"]
    for command, summary in ((first, info), (resumed, resumed_info)):
        assert (
            command.argv[command.argv.index("--json-schema") + 1] == response_schema()
        )
        assert command.session_file is not None
        assert command.session_file[0] == "--settings"
        assert command.session_file_index is None
        assert json.loads(command.session_file[1]) == {"permissions": {"deny": deny}}
        assert command.cwd == cwd
        assert command.env_overrides == expected_env
        assert summary["web"] is web and summary["web_search"] == (
            "native" if web else "deny_by_hook"
        )
        assert summary["web_url_access"] == ("native" if web else "deny")
        assert summary["context_filter"] == "partial"
    assert resumed.argv[-2:] == ("--conversation", SESSION)
    assert not any(flag.startswith(("--model", "--effort")) for flag in resumed.argv)
    assert resumed.accept_input is not None
    assert resumed.accept_input(json.dumps(_init()).encode())
    assert not resumed.accept_input(json.dumps(_init(OTHER)).encode())


def test_agy_keeps_only_the_overridden_cli_deny_rules():
    data = {
        "status": "SUCCESS",
        "command": {
            "name": "permissions",
            "data": {
                "permissions": [
                    {
                        "scope": "global",
                        "deny": ["command(printf)", "read_url(*)"],
                        "ask": ["read_url(example.com)"],
                        "allow": ["command(pwd)"],
                    },
                    {"scope": "project", "deny": ["command(true)"]},
                    {"scope": "shared", "deny": ["command(echo)"]},
                ],
            },
        },
    }
    deny, _ = _global_rules(json.dumps(data).encode(), include_allow=False)
    worker, _ = AgyAdapter().command(
        _task(web=True), Path("/test/work"), existing_deny=deny
    )
    assert worker.session_file is not None
    assert json.loads(worker.session_file[1]) == {
        "permissions": {
            "deny": ["command(printf)", "read_url(*)", "mcp(*)"],
        }
    }
    deny, allow = _global_rules(json.dumps(data).encode(), include_allow=True)
    worker, _ = AgyAdapter().command(
        _task(version="1.5.21", web=True),
        Path("/test/work"),
        existing_deny=deny,
        existing_allow=allow,
        workspace_access=WorkspaceAccess(
            worktree="/repo A", temp_dir="/temp A", runtime_dirs=["/runtime A"]
        ),
        session_id=SESSION,
    )
    assert worker.session_file is not None
    assert json.loads(worker.session_file[1]) == {
        "permissions": {
            "deny": [
                "command(printf)",
                "read_url(*)",
                "mcp(*)",
                "write_file(/repo A/.git)",
            ],
            "allow": [
                "command(pwd)",
                "write_file(/repo A)",
                "write_file(/temp A)",
                "read_file(/runtime A)",
            ],
        }
    }
    assert worker.argv[-3:] == ("--conversation", SESSION, "--sandbox")
    assert "--add-dir" not in worker.argv
    assert worker.accept_input and worker.accept_input(json.dumps(_init()).encode())
    assert "/runtime A" not in worker.argv


def _tool_step(index, tool, state, parameters, *, output=None, error=None):
    info = {"name": tool, "parameters": parameters}
    if output is not None:
        info["output"] = output
    if error is not None:
        info["error"] = {"type": "TOOL_ERROR", "message": error}
    return {
        "event": "step_update",
        "step_update": {
            "conversation_id": SESSION,
            "step_index": index,
            "state": state,
            "step_type": "tool",
            "tool_name": tool,
            "tool_info": info,
        },
    }


# Formats below are copied from agy 1.5.25 stream-json output.
OUTSIDE = "/test/outside/note.txt"
ASK_DENIAL = (
    f'permission check failed for read_file "{OUTSIDE}": '
    f"user denied permission for read_file({OUTSIDE})\n"
    "Do not attempt to circumvent this denial by rephrasing the command."
)
HEADLESS_STDERR = (
    'jetski: no output produced — a tool required the "read_file" permission '
    "that headless mode cannot prompt for, so it was auto-denied. Add an "
    "allow-rule under permissions.allow in settings.json (e.g. read_file(<target>))."
).encode()
GIT_EXCLUDE = "/test/checkout/.git/info/exclude"
RULE_DENIAL = (
    f'permission check failed for write_file "{GIT_EXCLUDE}": Permission denied '
    f"for write_file({GIT_EXCLUDE}). Matches user-configured deny rule."
)
SANDBOX_OUTPUT = (
    "Command exited with code 1.\n\n"
    "There were sandbox errors that may or may not be related to the failure. "
    "If you think the failure is because of running in the sandbox, you can run "
    "the command again with `BypassSandbox` set to true to request explicit user "
    "permission.\n\nCommand output:\n"
    "xcode-select: error: unable to read data link at '/var/db/xcode_select_link', "
    "expected symbolic link (Operation not permitted)\r\n"
    "xcode-select: error: No developer tools were found and no install could be "
    "requested (possibly because there is no active GUI session).\r\n"
    "See `man xcode-select` for more details.\r\n"
)


@pytest.mark.parametrize("web", (False, True))
def test_agy_reports_explicit_denial_and_keeps_the_final_answer(web):
    step = _tool_step(4, "edit_file", "ERROR", {"Path": GIT_EXCLUDE}, error=RULE_DENIAL)
    result = AgyAdapter().parse(_output(_init(), step, _result()), _task(web=web))
    assert result.error is None
    assert result.response == RESPONSE and result.session_id == SESSION
    assert result.model is None and result.usage == Usage(
        session=UsageCounts(input_tokens=120, cached_input_tokens=20, output_tokens=7)
    )
    (warning,) = result.warnings
    assert warning.code == "tool_permission_denied"
    assert "write_file" in warning.message
    assert warning.detail == f"write_file {GIT_EXCLUDE}: {RULE_DENIAL}"


def test_agy_reports_a_round_ended_by_a_headless_permission_ask():
    events = (
        _init(),
        {
            "event": "step_update",
            "step_update": {
                "step_type": "agent_response",
                "state": "DONE",
                "text_delta": "Reading the note first.",
            },
        },
        _tool_step(2, "run_command", "DONE", {"CommandLine": "pytest"}, output="ok"),
        _tool_step(3, "read_file", "ACTIVE", {"Path": OUTSIDE}),
        _tool_step(3, "read_file", "ERROR", {"Path": OUTSIDE}, error=ASK_DENIAL),
        _result(
            response="",
            num_turns=1,
            denied_actions=[{"action": "read_file", "display_name": "ReadFile"}],
        ),
    )
    result = AgyAdapter().parse(_output(*events, stderr=HEADLESS_STDERR), _task())
    assert result.error is not None
    assert result.error.code == "worker_permission_denied"
    assert "read_file" in result.error.message
    detail = result.error.detail or ""
    assert (
        f'read_file {OUTSIDE}: permission check failed for read_file "{OUTSIDE}"'
        in detail
    )
    assert "jetski: no output produced" in detail
    assert "Steps before the round ended: run_command DONE, read_file ERROR" in detail
    assert "circumvent" not in detail
    assert result.response == "Reading the note first."
    assert result.session_id == SESSION
    (warning,) = result.warnings
    assert warning.code == "tool_permission_denied"
    assert warning.detail and OUTSIDE in warning.detail


@pytest.mark.parametrize("web", (False, True))
def test_agy_separates_sandbox_failures_from_permission_denials(web):
    command = "git -C /test/checkout status"
    step = _tool_step(
        2, "run_command", "DONE", {"CommandLine": command}, output=SANDBOX_OUTPUT
    )
    result = AgyAdapter().parse(_output(_init(), step, _result()), _task(web=web))
    assert result.error is None
    (warning,) = result.warnings
    assert warning.code == "sandbox_error"
    assert warning.detail == (
        f"run_command {command}\n"
        "xcode-select: error: unable to read data link at "
        "'/var/db/xcode_select_link', expected symbolic link (Operation not permitted)"
    )


def test_agy_ignores_permission_words_in_ordinary_tool_output():
    step = _tool_step(
        2,
        "run_command",
        "DONE",
        {"CommandLine": "grep -r denied docs"},
        output="docs/a.md: Permission denied by the user-configured deny rule",
    )
    result = AgyAdapter().parse(_output(_init(), step, _result()), _task(web=True))
    assert result.error is None and result.warnings == ()


def test_agy_keeps_partial_text_and_known_id_on_crash():
    step = {
        "event": "step_update",
        "step_update": {
            "state": "ACTIVE",
            "step_type": "agent_response",
            "text_delta": "Some text 🌱",
        },
    }
    result = AgyAdapter().parse(_output(_init(), step, returncode=-9), _task())
    assert result.response == "Some text 🌱" and result.session_id == SESSION
    assert result.error is not None and result.error.code == "worker_failed"

    conflict = AgyAdapter().parse(
        _output(_init(), _result(conversation_id=OTHER)), _task()
    )
    assert conflict.session_id is None
    assert conflict.error is not None and conflict.error.code == "session_unavailable"


@pytest.mark.parametrize("structured", [{"answer": "Final 🌱", "artifacts": []}, None])
def test_agy_native_structured_output_takes_precedence(structured):
    text = '{"answer":"different","artifacts":[]}'
    native = _output(_init(), _result(response=text, structured_output=structured))
    result = AgyAdapter().parse(native, _task())
    assert result.candidate_response == structured
    assert result.response == text


@pytest.mark.parametrize("as_text", (False, True))
def test_agy_candidate_comes_from_final_response(as_text):
    adapter = AgyAdapter()
    answer = {"answer": "Final answer", "artifacts": ["declared.txt"]}
    response = json.dumps(answer) if as_text else answer
    step = {
        "event": "step_update",
        "step_update": {
            "step_type": "agent_response",
            "text_delta": '{"answer":"draft","artifacts":[]}',
        },
    }
    result = adapter.parse(_output(_init(), step, _result(response=response)), _task())
    assert result.error is None
    assert result.candidate_response == response
    incomplete = adapter.parse(_output(_init(), step), _task())
    assert incomplete.candidate_response is None
    assert incomplete.response == step["step_update"]["text_delta"]
    assert incomplete.error is not None


@pytest.mark.parametrize(
    ("detail", "code", "field"),
    [
        (
            "invalid model selection: --model foo-low conflicts with --effort=medium",
            "unsupported_effort",
            "effort",
        ),
        (
            "invalid model selection: model foo is not recognized",
            "model_unavailable",
            "model",
        ),
        (
            'warning: conversation "invalid" not found',
            "session_unavailable",
            "session_id",
        ),
        ("authentication required", "authentication_failed", None),
    ],
)
def test_agy_categorizes_native_errors(detail, code, field):
    result = AgyAdapter().parse(
        _output(
            _result(status="ERROR", error=detail, response="", conversation_id=""),
            returncode=1,
        ),
        _task(),
    )
    assert result.error is not None
    assert (result.error.code, result.error.field, result.error.detail) == (
        code,
        field,
        detail,
    )


def test_agy_trims_native_profile_failure_and_preserves_actionable_reason():
    actionable = (
        "Failed to start: open profile/installation_id: operation not permitted"
    )
    stack = f"panic: failed to initialize\ngoroutine 1\ninternal/main.go:732\n{actionable}\nother Go line\n"
    result = AgyAdapter().parse(_output(stderr=stack.encode(), returncode=1), _task())
    assert result.error is not None and result.error.code == "worker_start_failed"
    assert result.error.detail == actionable
    assert "permission to access the native agy profile" in result.error.remedy


@pytest.mark.asyncio
async def test_agy_permissions_preserves_native_failure_evidence(monkeypatch, tmp_path):
    blocked = "Failed to start: listen tcp 127.0.0.1:0: bind: operation not permitted"
    outputs = iter(
        (Output(b"Authentication required\n", b"", 1), Output(b"", blocked.encode(), 1))
    )

    async def run_process(command):
        return next(outputs)

    profile = (tmp_path / "agy-profile").resolve()
    profile.mkdir(mode=0o700)
    install_web_hook(profile)
    monkeypatch.setattr(agy_hooks, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(workspace_access, "run_process", run_process)
    for code, detail in (
        ("authentication_failed", "Authentication required"),
        ("worker_start_failed", blocked),
    ):
        with pytest.raises(WorkerError) as rejected:
            await AgyAdapter().prepare_command(
                _task(version="1.5.28", config_dir=str(profile)), tmp_path
            )
        assert rejected.value.error.code == code
        assert rejected.value.error.detail == detail
        assert (
            "permission to access the native agy profile"
            not in rejected.value.error.remedy
        )


@pytest.mark.parametrize(
    ("parent_env", "round_web", "expected"),
    [
        ("1", False, "0"),
        ("0", True, "1"),
        (None, False, "0"),
        (None, True, "1"),
    ],
)
def test_agy_command_environment_overrides_parent_web_env_on_start_and_resume(
    monkeypatch, parent_env, round_web, expected
):
    if parent_env is None:
        monkeypatch.delenv("DRY_WORKER_WEB", raising=False)
    else:
        monkeypatch.setenv("DRY_WORKER_WEB", parent_env)

    adapter = AgyAdapter()
    cwd = Path("/test/work")
    for session_id in (None, SESSION):
        command, summary = adapter.command(
            _task(web=round_web), cwd, session_id=session_id
        )
        env = command_environment(command)
        assert env is not None
        assert env["DRY_WORKER_WEB"] == expected
        assert env["DRY_WORKER_DEPTH"] == "1"
        assert summary["web"] is round_web
        assert summary["web_url_access"] == ("native" if round_web else "deny")
        assert summary["web_search"] == ("native" if round_web else "deny_by_hook")
        assert summary["context_filter"] == "partial"


@pytest.mark.asyncio
async def test_agy_prepare_command_web_false_preflight_blocks_before_permissions_query(
    monkeypatch, tmp_path
):
    adapter = AgyAdapter()
    profile = (tmp_path / "agy-profile").resolve()
    profile.mkdir(mode=0o700)
    target = hooks_path(profile)

    async def fail_if_queried(_command):
        raise AssertionError("existing_permissions must not run before preflight")

    monkeypatch.setattr(workspace_access, "run_process", fail_if_queried)
    monkeypatch.setattr(agy_hooks, "sys", SimpleNamespace(platform="darwin"))

    # 1. Missing hooks.json on old profile -> configuration_invalid, read-only (no .gemini created).
    with pytest.raises(WorkerError) as exc_info:
        await adapter.prepare_command(
            _task(version="1.5.28", config_dir=str(profile)), tmp_path
        )
    err = exc_info.value.error
    assert err.code == "configuration_invalid" and err.field == "web"
    assert str(target) in err.message
    assert "dry-worker init" in err.remedy and "skip login" in err.remedy.lower()
    assert "web=true" not in err.remedy
    assert not (profile / ".gemini").exists()

    # 2. hooks.json without managed group -> configuration_invalid, file untouched.
    target.parent.mkdir(mode=0o700, parents=True)
    other_only = b'{"user-hook": {"enabled": true}}\n'
    target.write_bytes(other_only)
    snap = (target.read_bytes(), target.lstat().st_ino, target.lstat().st_mtime_ns)
    with pytest.raises(WorkerError) as exc_info:
        await adapter.prepare_command(
            _task(version="1.5.28", config_dir=str(profile)), tmp_path
        )
    assert exc_info.value.error.code == "configuration_invalid"
    assert "dry-worker init" in exc_info.value.error.remedy
    assert (
        target.read_bytes(),
        target.lstat().st_ino,
        target.lstat().st_mtime_ns,
    ) == snap

    # 3. Disabled and modified managed hook group -> conflict diagnostic, file untouched.
    group_name, group = load_packaged_web_hook()
    for variant, expect_disabled in (
        ({**group, "enabled": False}, True),
        ({**group, "extra": True}, False),
    ):
        raw = json.dumps({group_name: variant}).encode("utf-8")
        target.write_bytes(raw)
        snap = (target.read_bytes(), target.lstat().st_ino, target.lstat().st_mtime_ns)
        with pytest.raises(WorkerError) as exc_info:
            await adapter.prepare_command(
                _task(version="1.5.28", config_dir=str(profile)), tmp_path
            )
        err = exc_info.value.error
        assert err.code == "configuration_invalid"
        assert str(target) in err.message and "conflict" in err.remedy.lower()
        if expect_disabled:
            assert "disabled" in err.message.lower()
        assert (
            target.read_bytes(),
            target.lstat().st_ino,
            target.lstat().st_mtime_ns,
        ) == snap

    # 4. Corrupt JSON -> configuration_invalid without echoing file content.
    secret = "DO_NOT_ECHO_PREFLIGHT_SECRET"
    target.write_bytes(f'{{"broken": "{secret}"'.encode())
    with pytest.raises(WorkerError) as exc_info:
        await adapter.prepare_command(
            _task(version="1.5.28", config_dir=str(profile)), tmp_path
        )
    err = exc_info.value.error
    assert err.code == "configuration_invalid"
    assert secret not in err.message and secret not in err.remedy
    assert secret not in (err.detail or "")

    # 5. Unsupported or unknown versions -> version diagnostic before disk.
    for bad_version in ("1.4.27", "1.7.0", None):
        with pytest.raises(WorkerError) as exc_info:
            await adapter.prepare_command(
                _task(version=bad_version, config_dir=str(profile)), tmp_path
            )
        err = exc_info.value.error
        assert err.code == "configuration_invalid"
        assert (bad_version or "version unknown") in err.message
        assert "1.5.x, 1.6.x" in err.message and "1.5.x, 1.6.x" in err.remedy
        assert "dry-worker init" not in err.remedy and "web=true" not in err.remedy

    # 6. Unverified platform (freebsd) even with 1.5.28 and a valid hook -> rejected before permissions.
    target.unlink()
    install_web_hook(profile)
    monkeypatch.setattr(agy_hooks, "sys", SimpleNamespace(platform="freebsd"))
    with pytest.raises(WorkerError) as exc_info:
        await adapter.prepare_command(
            _task(version="1.5.28", config_dir=str(profile)), tmp_path
        )
    err = exc_info.value.error
    assert err.code == "configuration_invalid"
    assert "freebsd" in err.message and "1.5.28" in err.message
    assert "1.5.x, 1.6.x" in err.remedy and "dry-worker init" not in err.remedy

    # 7. Explicit web=True succeeds on an old profile (no hook) and unverified version/platform.
    old_profile = (tmp_path / "old-profile").resolve()
    old_profile.mkdir(mode=0o700)
    permissions_reply = json.dumps(
        {
            "status": "SUCCESS",
            "command": {
                "name": "permissions",
                "data": {
                    "permissions": [{"scope": "global", "deny": ["command(user-deny)"]}]
                },
            },
        }
    ).encode()

    async def fake_permissions(_command):
        return Output(permissions_reply, b"", 0)

    monkeypatch.setattr(workspace_access, "run_process", fake_permissions)
    command, summary = await adapter.prepare_command(
        _task(web=True, version="1.5.24", config_dir=str(old_profile)), tmp_path
    )
    assert command.session_file is not None
    assert json.loads(command.session_file[1]) == {
        "permissions": {"deny": ["command(user-deny)", "mcp(*)"]}
    }
    assert command.env_overrides is not None
    assert command.env_overrides["DRY_WORKER_WEB"] == "1"
    assert summary["web"] is True and summary["web_search"] == "native"
    assert summary["web_url_access"] == "native"
    assert summary["context_filter"] == "partial"
    assert not (old_profile / ".gemini").exists()


@pytest.mark.asyncio
async def test_agy_prepare_command_merges_denies_and_never_modifies_hook_or_lock(
    monkeypatch, tmp_path
):
    profile = (tmp_path / "agy-profile").resolve()
    profile.mkdir(mode=0o700)
    target = install_web_hook(profile)
    lock_file = profile / ".drydock-hooks.lock"
    if lock_file.exists():
        lock_file.unlink()
    before = (target.read_bytes(), target.lstat().st_ino, target.lstat().st_mtime_ns)

    permissions_reply = json.dumps(
        {
            "status": "SUCCESS",
            "command": {
                "name": "permissions",
                "data": {
                    "permissions": [
                        {
                            "scope": "global",
                            "deny": ["command(user-deny)", "write_file(/secret)"],
                        }
                    ]
                },
            },
        }
    ).encode()

    async def fake_permissions(_command):
        return Output(permissions_reply, b"", 0)

    monkeypatch.setattr(agy_hooks, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(workspace_access, "run_process", fake_permissions)
    adapter = AgyAdapter()

    for web in (False, True):
        for session_id in (None, SESSION):
            command, summary = await adapter.prepare_command(
                _task(web=web, version="1.5.28", config_dir=str(profile)),
                tmp_path,
                session_id=session_id,
            )
            assert command.session_file is not None
            expected_deny = ["command(user-deny)", "write_file(/secret)", "mcp(*)"]
            if not web:
                expected_deny += ["read_url(*)", "execute_url(*)"]
            assert json.loads(command.session_file[1]) == {
                "permissions": {"deny": expected_deny}
            }
            assert summary["context_filter"] == "partial"
            assert summary["web_search"] == ("native" if web else "deny_by_hook")
            assert summary["web_url_access"] == ("native" if web else "deny")

    assert (
        target.read_bytes(),
        target.lstat().st_ino,
        target.lstat().st_mtime_ns,
    ) == before
    assert not lock_file.exists()
    assert HOOK_GROUP_NAME in json.loads(target.read_text(encoding="utf-8"))
