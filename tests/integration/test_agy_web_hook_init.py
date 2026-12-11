"""Integration tests for TASK-002 agy Web hook installation during dry-worker init."""

from __future__ import annotations

import json
import multiprocessing
import tomllib
from pathlib import Path

from test_worker_profiles import DISABLE, DOWN, ENTER, SETUP, run_init
from test_worker_profiles import profile_workers as profile_workers

from drydock_agents.adapters.agy.hooks import (
    HOOK_GROUP_NAME,
    hooks_path,
    install_web_hook,
    load_packaged_web_hook,
    verify_web_hook,
)


def _concurrent_install(profile, barrier):
    barrier.wait(timeout=15)
    install_web_hook(profile)


def test_concurrent_subprocesses_install_single_managed_group(tmp_path: Path):
    profile = (tmp_path / "agy").resolve()
    profile.mkdir(mode=0o700)
    target = hooks_path(profile)
    target.parent.mkdir(mode=0o700, parents=True)
    target.write_text('{"user-existing":{"threshold":1.000000000000000000001}}')
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(2)
    writers = [
        context.Process(target=_concurrent_install, args=(profile, barrier))
        for _ in range(2)
    ]
    try:
        for writer in writers:
            writer.start()
        for writer in writers:
            writer.join(timeout=20)
            assert writer.exitcode == 0
    finally:
        for writer in writers:
            if writer.is_alive():
                writer.kill()
                writer.join()

    assert "1.000000000000000000001" in target.read_text()
    parsed = json.loads(target.read_text(encoding="utf-8"))
    assert list(parsed.keys()) == ["user-existing", HOOK_GROUP_NAME]
    assert verify_web_hook(profile).ok
    assert list(target.parent.glob(".hooks.json.tmp-*")) == []


def test_init_installs_hook_on_agy_skip_login_and_keeps_it_on_login_cancel(
    fixture_entry, fixture_env, profile_workers, monkeypatch
):
    agy_profile = (profile_workers / "agy").resolve()
    monkeypatch.setenv("FIXTURE_SETUP_NEEDED", "agy")

    # 1. Selecting agy and cancelling login still installs the hook, without saving config.toml.
    code, output = run_init(
        fixture_entry,
        fixture_env,
        ("Select workers to enable", DOWN * 2 + b" " + ENTER),
        ("Native sign-in for agy", b"cancel\n"),
    )
    assert code == 1, output
    assert verify_web_hook(agy_profile).ok
    assert not (profile_workers / "config.toml").exists()

    # 2. Selecting agy and skipping login succeeds, keeps the exact hook inode, and saves config.toml.
    target = hooks_path(agy_profile)
    inode_before = target.lstat().st_ino
    code, output = run_init(
        fixture_entry,
        fixture_env,
        ("Select workers to enable", DOWN * 2 + b" " + ENTER),
        ("Native sign-in for agy", b"skip\n"),
    )
    assert code == 0 and "Saved enabled backends" in output, output
    assert target.lstat().st_ino == inode_before
    assert tomllib.loads((profile_workers / "config.toml").read_text()) == {
        "enabled_backends": ["agy"]
    }


def test_init_skips_hook_when_agy_unselected_or_disabled_and_aborts_save_on_conflict(
    fixture_entry, fixture_env, profile_workers, monkeypatch
):
    agy_profile = (profile_workers / "agy").resolve()
    config_toml = profile_workers / "config.toml"
    monkeypatch.setenv("FIXTURE_SETUP_NEEDED", "codex,agy")

    # 1. Selecting only codex does NOT install agy's hook.
    code, output = run_init(
        fixture_entry,
        fixture_env,
        ("Select workers to enable", b" " + ENTER),
        ("Native sign-in for codex", b"skip\n"),
    )
    assert code == 0, output
    assert not hooks_path(agy_profile).exists()
    assert tomllib.loads(config_toml.read_text()) == {"enabled_backends": ["codex"]}

    # 2. Disabling workers does NOT install agy's hook.
    code, output = run_init(
        fixture_entry,
        fixture_env,
        DISABLE,
        ("Select workers to disable", b" " + ENTER),
    )
    assert code == 0, output
    assert not hooks_path(agy_profile).exists()
    assert tomllib.loads(config_toml.read_text()) == {"enabled_backends": []}

    # 3. Conflict in agy hooks.json fails init and does NOT save pending enabled backends.
    config_toml.write_text('enabled_backends = ["codex"]\n')
    agy_profile.mkdir(mode=0o700, exist_ok=True)
    group_name, group = load_packaged_web_hook()
    conflict_raw = json.dumps({group_name: {**group, "enabled": False}}).encode("utf-8")
    target = hooks_path(agy_profile)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    target.write_bytes(conflict_raw)

    code, output = run_init(
        fixture_entry,
        fixture_env,
        SETUP,
        ("Select workers to set up", DOWN * 2 + b" " + ENTER),
    )
    assert code == 2 and "[configuration_invalid]" in output, output
    assert target.read_bytes() == conflict_raw
    assert tomllib.loads(config_toml.read_text()) == {"enabled_backends": ["codex"]}
