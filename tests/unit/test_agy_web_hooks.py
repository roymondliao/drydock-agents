"""Unit tests for TASK-001 agy Web tool hook contract, read-only verification, and gate."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from drydock_agents.adapters.agy import hooks as agy_hooks
from drydock_agents.adapters.agy.hooks import (
    HOOK_GROUP_NAME,
    hooks_path,
    json_values_equal,
    load_packaged_web_hook,
    supported_web_hook_versions,
    supports_web_hooks,
    verify_web_hook,
)
from drydock_agents.core.harness_support import FEATURES, supported_versions, supports

EXPECTED_TOOLS = (
    "search_web",
    "read_url_content",
    "open_browser_url",
    "read_browser_page",
    "browser_subagent",
)
DENY_PAYLOAD = {
    "decision": "deny",
    "reason": "Web access is disabled for this Drydock round.",
}


def _make_profile(tmp_path: Path, name: str = "agy") -> Path:
    profile = (tmp_path / name).resolve()
    profile.mkdir(mode=0o700)
    return profile


def _write_hooks(profile: Path, raw: bytes) -> Path:
    target = hooks_path(profile)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    target.write_bytes(raw)
    return target


def test_packaged_matcher_matches_exact_five_tools_only():
    group_name, group = load_packaged_web_hook()
    assert group_name == HOOK_GROUP_NAME
    assert group["enabled"] is True
    (entry,) = group["PreToolUse"]
    matcher = re.compile(entry["matcher"])

    for tool in EXPECTED_TOOLS:
        assert matcher.search(tool) is not None

    non_matching = (
        "read_file",
        "write_file",
        "run_command",
        "mcp__search_web",
        "my_search_web",
        "search_web_v2",
        "prefix_read_url_content",
        "read_url_content_extra",
        "open_browser_url2",
        "read_browser_page_text",
        "browser_subagent_helper",
        "search_web ",
        " search_web",
    )
    for tool in non_matching:
        assert matcher.search(tool) is None, f"Unexpected match for {tool!r}"


@pytest.mark.parametrize(
    ("env_value", "expected"),
    [
        ("1", {"decision": "allow"}),
        ("0", DENY_PAYLOAD),
        (None, DENY_PAYLOAD),
        ("", DENY_PAYLOAD),
        ("true", DENY_PAYLOAD),
        ("yes", DENY_PAYLOAD),
        ("2", DENY_PAYLOAD),
        ("01", DENY_PAYLOAD),
        (" 1", DENY_PAYLOAD),
        ("1 ", DENY_PAYLOAD),
    ],
)
def test_packaged_handler_command_stdout_and_exit_code(
    env_value: str | None, expected: dict[str, str]
):
    _, group = load_packaged_web_hook()
    command = group["PreToolUse"][0]["hooks"][0]["command"]
    env = {"PATH": os.defpath}
    if env_value is not None:
        env["DRY_WORKER_WEB"] = env_value

    result = subprocess.run(
        ["/bin/sh", "-c", command],
        env=env,
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    assert result.returncode == 0
    assert result.stderr == ""
    assert json.loads(result.stdout) == expected


def test_json_values_equal_distinguishes_types_and_list_order():
    assert json_values_equal({"a": True, "b": [1, 2]}, {"b": [1, 2], "a": True})
    assert not json_values_equal({"enabled": 1}, {"enabled": True})
    assert not json_values_equal({"enabled": 0}, {"enabled": False})
    assert not json_values_equal({"n": 1}, {"n": 1.0})
    assert not json_values_equal([1, 2], [2, 1])


def test_verify_web_hook_missing_valid_other_groups_and_read_only(tmp_path: Path):
    profile = _make_profile(tmp_path)

    # 1. Missing .gemini/config/hooks.json -> missing, does NOT create any directories.
    missing = verify_web_hook(profile)
    assert missing.status == "missing" and not missing.ok
    assert not (profile / ".gemini").exists()

    # 2. Other groups only -> missing_group, file untouched.
    other_only = _write_hooks(profile, b'{"user-hook": {"enabled": true}}\n')
    before = (
        other_only.read_bytes(),
        other_only.lstat().st_ino,
        other_only.lstat().st_mtime_ns,
    )
    res_other = verify_web_hook(profile)
    assert res_other.status == "missing_group" and not res_other.ok
    assert (
        other_only.read_bytes(),
        other_only.lstat().st_ino,
        other_only.lstat().st_mtime_ns,
    ) == before

    # 3. Valid group with reordered keys, custom whitespace, and sibling user groups -> valid.
    group_name, group = load_packaged_web_hook()
    reordered_group = {
        "PreToolUse": [
            {
                "hooks": [
                    {
                        "command": group["PreToolUse"][0]["hooks"][0]["command"],
                        "type": "command",
                    }
                ],
                "matcher": group["PreToolUse"][0]["matcher"],
            }
        ],
        "enabled": True,
    }
    combined = {
        "user-before": {"enabled": True},
        group_name: reordered_group,
        "user-after": {"enabled": False},
    }
    target = _write_hooks(profile, json.dumps(combined, indent=4).encode("utf-8"))
    before_valid = (
        target.read_bytes(),
        target.lstat().st_ino,
        target.lstat().st_mtime_ns,
    )
    res_valid = verify_web_hook(profile)
    assert res_valid.status == "valid" and res_valid.ok
    assert (
        target.read_bytes(),
        target.lstat().st_ino,
        target.lstat().st_mtime_ns,
    ) == before_valid


def test_verify_web_hook_rejects_invalid_json_duplicates_and_conflicts_without_modifying(
    tmp_path: Path,
):
    profile = _make_profile(tmp_path)
    group_name, group = load_packaged_web_hook()

    # Invalid JSON, non-object, NaN, and duplicate keys (top-level & nested).
    secret_marker = "TOP_SECRET_SHOULD_NOT_LEAK"
    invalid_payloads = (
        f'{{"broken": "{secret_marker}"'.encode(),
        b"\xff\xfe",
        b"[]",
        b'{"a": NaN}',
        (
            f'{{"{group_name}": {json.dumps(group)}, "{group_name}": {json.dumps(group)}}}'
        ).encode(),
        (
            f'{{"{group_name}": {{"enabled": false, "enabled": true, '
            f'"PreToolUse": {json.dumps(group["PreToolUse"])}}}}}'
        ).encode(),
    )
    for raw in invalid_payloads:
        target = _write_hooks(profile, raw)
        before = (
            target.read_bytes(),
            target.lstat().st_ino,
            target.lstat().st_mtime_ns,
        )
        res = verify_web_hook(profile)
        assert res.status == "invalid_json" and not res.ok
        assert res.detail is not None and secret_marker not in res.detail
        assert (
            target.read_bytes(),
            target.lstat().st_ino,
            target.lstat().st_mtime_ns,
        ) == before

    # Same-name conflicts: disabled, enabled=1 (int instead of bool), modified command, extra field.
    disabled = {**group, "enabled": False}
    int_enabled = {**group, "enabled": 1}
    extra_field = {**group, "extra": True}
    modified_cmd = {
        "enabled": True,
        "PreToolUse": [
            {
                "matcher": group["PreToolUse"][0]["matcher"],
                "hooks": [{"type": "command", "command": "echo allow"}],
            }
        ],
    }
    for variant, expect_disabled in (
        (disabled, True),
        (int_enabled, False),
        (extra_field, False),
        (modified_cmd, False),
    ):
        target = _write_hooks(
            profile, json.dumps({group_name: variant}).encode("utf-8")
        )
        before = (
            target.read_bytes(),
            target.lstat().st_ino,
            target.lstat().st_mtime_ns,
        )
        res = verify_web_hook(profile)
        assert res.status == "conflict" and not res.ok
        if expect_disabled:
            assert res.detail is not None and "disabled" in res.detail.lower()
        assert (
            target.read_bytes(),
            target.lstat().st_ino,
            target.lstat().st_mtime_ns,
        ) == before


def test_verify_web_hook_refuses_symlinks_hardlinks_fifos_and_cross_mount(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    group_name, group = load_packaged_web_hook()
    valid_bytes = json.dumps({group_name: group}).encode("utf-8")

    outside = (tmp_path / "outside").resolve()
    outside.mkdir(mode=0o700)
    outside_hooks = outside / "hooks.json"
    outside_hooks.write_bytes(valid_bytes)

    # 1. Symlinked hooks.json pointing to valid external JSON -> unsafe_path.
    p_file_sym = _make_profile(tmp_path, "p-file-sym")
    cfg = p_file_sym / ".gemini" / "config"
    cfg.mkdir(mode=0o700, parents=True)
    (cfg / "hooks.json").symlink_to(outside_hooks)
    assert verify_web_hook(p_file_sym).status == "unsafe_path"

    # 2. Symlinked .gemini/config directory -> unsafe_path.
    p_dir_sym = _make_profile(tmp_path, "p-dir-sym")
    (p_dir_sym / ".gemini").mkdir(mode=0o700)
    (p_dir_sym / ".gemini" / "config").symlink_to(outside)
    assert verify_web_hook(p_dir_sym).status == "unsafe_path"

    # 3. Symlinked profile root -> unsafe_path.
    real_p = _make_profile(tmp_path, "p-real")
    _write_hooks(real_p, valid_bytes)
    sym_p = tmp_path / "p-sym"
    sym_p.symlink_to(real_p)
    assert verify_web_hook(sym_p).status == "unsafe_path"

    # 4. Hardlinked hooks.json and FIFO -> unsafe_path (without blocking).
    p_hard = _make_profile(tmp_path, "p-hard")
    (p_hard / ".gemini" / "config").mkdir(mode=0o700, parents=True)
    os.link(outside_hooks, hooks_path(p_hard))
    assert verify_web_hook(p_hard).status == "unsafe_path"

    p_fifo = _make_profile(tmp_path, "p-fifo")
    (p_fifo / ".gemini" / "config").mkdir(mode=0o700, parents=True)
    os.mkfifo(hooks_path(p_fifo), 0o600)
    assert verify_web_hook(p_fifo).status == "unsafe_path"

    # 5. Cross-mount hooks.json -> unsafe_path.
    real_mount = agy_hooks.mount_identity
    calls = [0]

    def fake_mount(fd: int) -> int:
        calls[0] += 1
        return real_mount(fd) if calls[0] < 4 else real_mount(fd) + 999

    monkeypatch.setattr(agy_hooks, "mount_identity", fake_mount)
    assert verify_web_hook(real_p).status == "unsafe_path"


def test_web_hook_version_and_platform_gate_independent_of_existing_features():
    assert supported_web_hook_versions() == "1.5.x, 1.6.x"
    for version in ("1.5.0", "1.5.27", "1.5.29", "1.5.28-rc1", "1.5.28+build", "1.6.1"):
        assert supports_web_hooks(version, platform="darwin")

    for bad_version in (
        "1.5",
        "1.7.0",
        "",
        None,
    ):
        assert supports_web_hooks(bad_version, platform="darwin") is False

    assert supports_web_hooks("1.5.28", platform="linux")
    for bad_platform in ("freebsd", "win32"):
        assert supports_web_hooks("1.5.28", platform=bad_platform) is False

    # Existing browser and workspace_access gates remain completely unaffected.
    assert FEATURES == ("workspace_access", "browser")
    assert supports("agy", "browser", "1.5.24", platform="darwin") is True
    assert supports("agy", "browser", "1.5.28", platform="darwin") is True
    assert supports("agy", "browser", "1.5.28", platform="linux") is True
    assert supports("agy", "workspace_access", "1.5.24", platform="linux") is True
    assert supported_versions("agy", "browser") == "1.5.x, 1.6.x"
    assert supported_versions("agy", "workspace_access") == "1.5.x, 1.6.x"


def test_install_web_hook_fresh_merge_idempotent_and_preserves_existing_data(
    tmp_path: Path,
):
    # 1. Fresh profile: creates .gemini/config/hooks.json (0600) with managed group.
    fresh = _make_profile(tmp_path, "fresh-agy")
    installed = agy_hooks.install_web_hook(fresh)
    assert installed == hooks_path(fresh)
    assert verify_web_hook(fresh).ok
    assert (installed.lstat().st_mode & 0o777) == 0o600
    assert list(installed.parent.glob(".hooks.json.tmp-*")) == []

    # Rerun on matching config preserves bytes, inode, and mtime.
    before = (
        installed.read_bytes(),
        installed.lstat().st_ino,
        installed.lstat().st_mtime_ns,
    )
    assert agy_hooks.install_web_hook(fresh) == installed
    assert (
        installed.read_bytes(),
        installed.lstat().st_ino,
        installed.lstat().st_mtime_ns,
    ) == before

    # 2. Existing profile with login/conversation data and other hook groups:
    # appends Drydock group while preserving group order and unrelated profile files.
    existing = _make_profile(tmp_path, "existing-agy")
    auth_file = existing / ".gemini" / "oauth_creds.json"
    conv_file = existing / ".gemini" / "conversations" / "session-1.json"
    auth_file.parent.mkdir(mode=0o700, parents=True)
    conv_file.parent.mkdir(mode=0o700, parents=True)
    auth_file.write_text('{"token":"keep"}')
    conv_file.write_text('{"turns":1}')
    _write_hooks(
        existing,
        json.dumps(
            {
                "user-first": {"enabled": True},
                "user-second": {"enabled": False},
            }
        ).encode("utf-8"),
    )

    merged_path = agy_hooks.install_web_hook(existing)
    parsed = json.loads(merged_path.read_text(encoding="utf-8"))
    assert list(parsed.keys()) == ["user-first", "user-second", HOOK_GROUP_NAME]
    assert parsed["user-first"] == {"enabled": True}
    assert parsed["user-second"] == {"enabled": False}
    assert verify_web_hook(existing).ok
    assert auth_file.read_text() == '{"token":"keep"}'
    assert conv_file.read_text() == '{"turns":1}'


def test_install_web_hook_conflict_corrupt_external_edit_and_publish_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from drydock_agents.core.errors import WorkerError

    group_name, group = load_packaged_web_hook()

    # 1. Same-name conflict (disabled or modified) -> WorkerError, original untouched.
    for variant in ({**group, "enabled": False}, {**group, "extra": 1}):
        prof = _make_profile(tmp_path, f"conflict-{len(variant)}")
        raw = json.dumps({group_name: variant}).encode("utf-8")
        target = _write_hooks(prof, raw)
        ino = target.lstat().st_ino
        with pytest.raises(WorkerError) as exc_info:
            agy_hooks.install_web_hook(prof)
        assert exc_info.value.error.code == "configuration_invalid"
        assert str(target) in exc_info.value.error.remedy
        assert target.read_bytes() == raw and target.lstat().st_ino == ino

    # 2. Corrupt JSON -> WorkerError without echoing file content, original untouched.
    corrupt_prof = _make_profile(tmp_path, "corrupt")
    secret = "PRIVATE_HOOK_CONTENT_DO_NOT_ECHO"
    corrupt_raw = f'{{"broken": "{secret}"'.encode()
    corrupt_target = _write_hooks(corrupt_prof, corrupt_raw)
    with pytest.raises(WorkerError) as exc_info:
        agy_hooks.install_web_hook(corrupt_prof)
    assert exc_info.value.error.code == "configuration_invalid"
    assert secret not in (exc_info.value.error.message or "")
    assert secret not in (exc_info.value.error.detail or "")
    assert corrupt_target.read_bytes() == corrupt_raw

    # 3. External file appears right before exclusive initial link -> does NOT overwrite!
    race_new = _make_profile(tmp_path, "race-new")
    real_stage = agy_hooks._write_staged_temp
    external_content = b'{"external-new": {"enabled": true}}\n'

    def appear_during_stage(config_fd: int, payload: bytes):
        staged = real_stage(config_fd, payload)
        hooks_path(race_new).write_bytes(external_content)
        return staged

    monkeypatch.setattr(agy_hooks, "_write_staged_temp", appear_during_stage)
    with pytest.raises(WorkerError) as exc_info:
        agy_hooks.install_web_hook(race_new)
    assert exc_info.value.error.code == "configuration_invalid"
    assert hooks_path(race_new).read_bytes() == external_content
    assert list(hooks_path(race_new).parent.glob(".hooks.json.tmp-*")) == []

    # 4. External edit right before replace on existing file -> does NOT overwrite!
    race_edit = _make_profile(tmp_path, "race-edit")
    _write_hooks(race_edit, b'{"before": {"enabled": true}}\n')
    edited_content = b'{"before": {"enabled": true}, "edited": {"enabled": false}}\n'

    def edit_during_stage(config_fd: int, payload: bytes):
        staged = real_stage(config_fd, payload)
        hooks_path(race_edit).write_bytes(edited_content)
        return staged

    monkeypatch.setattr(agy_hooks, "_write_staged_temp", edit_during_stage)
    with pytest.raises(WorkerError) as exc_info:
        agy_hooks.install_web_hook(race_edit)
    assert exc_info.value.error.code == "configuration_invalid"
    assert hooks_path(race_edit).read_bytes() == edited_content
    assert list(hooks_path(race_edit).parent.glob(".hooks.json.tmp-*")) == []

    # 5. Failure during publish (os.replace raises OSError) -> cleans temp & preserves original.
    monkeypatch.setattr(agy_hooks, "_write_staged_temp", real_stage)
    fail_pub = _make_profile(tmp_path, "fail-publish")
    orig_raw = b'{"keep": {"enabled": true}}\n'
    orig_target = _write_hooks(fail_pub, orig_raw)

    def fail_replace(*_args, **_kwargs):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(agy_hooks.os, "replace", fail_replace)
    with pytest.raises(WorkerError) as exc_info:
        agy_hooks.install_web_hook(fail_pub)
    assert exc_info.value.error.code == "configuration_invalid"
    assert orig_target.read_bytes() == orig_raw
    assert list(orig_target.parent.glob(".hooks.json.tmp-*")) == []


def test_init_and_preflight_with_aliased_account_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    profile = home / ".drydock-agents" / "agy"
    profile.mkdir(mode=0o700, parents=True)
    alias = tmp_path / "home-alias"
    alias.symlink_to(home)
    monkeypatch.setattr(agy_hooks.profiles, "account_home", lambda: alias)
    selected = alias / ".drydock-agents" / "agy"
    agy_hooks.install_web_hook(selected)
    assert agy_hooks.verify_web_hook(selected).ok
