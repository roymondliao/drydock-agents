"""Profile isolation and lock boundaries on directories under tmp_path only."""

import asyncio
import errno
import fcntl
import json
import os
import sys

import pytest

from drydock_agents.core import profile_lock
from drydock_agents.core.adapter import Command
from drydock_agents.core.cleanup import CleanupError, ProfileKey, Reason
from drydock_agents.core.execution import run_process
from drydock_agents.core.profile_lock import AccountProfiles, shared
from drydock_agents.core.profiles import apply_profile, profile_command
from drydock_agents.core.schemas import Status, TaskResult

# Dispatch removes these for agy only.
AGY_ONLY = {
    "USERPROFILE",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_STATE_HOME",
    "XDG_CACHE_HOME",
    "CLOUDSDK_CONFIG",
}


async def current_key(backend="claude"):
    async with AccountProfiles().open(backend) as profile:
        return profile.key


def replace_profile(root, backend="claude"):
    old = root / f"{backend}-old"
    (root / backend).rename(old)
    (root / backend).mkdir(mode=0o700)
    return old


def assert_unlocked(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(fd)


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["claude", "codex", "agy"])
async def test_dispatch_and_cleanup_children_ignore_daily_settings(
    account_profiles, tmp_path, monkeypatch, backend
):
    daily = tmp_path / "daily"
    for name in AGY_ONLY | {
        "HOME",
        "CODEX_HOME",
        "CODEX_SQLITE_HOME",
        "CLAUDE_CONFIG_DIR",
        "CLAUDE_SECURESTORAGE_CONFIG_DIR",
        "GEMINI_CLI_HOME",
        "ANTIGRAVITY_CONFIG_REL_DIR",
    }:
        monkeypatch.setenv(name, str(daily))
    monkeypatch.setenv("ANTHROPIC_API_KEY", str(daily))
    profile = account_profiles / backend
    command = Command(
        (sys.executable, "-c", "import json, os; print(json.dumps(dict(os.environ)))"),
        tmp_path,
        {"EXTRA": "kept"},
    )
    task = TaskResult(
        backend=backend,
        executable=sys.executable,
        status=Status.PREPARING,
        effort="backend_default",
        web=False,
        timeout_s=900,
        host="fixture",
        config_dir=str(profile),
    )
    cleanup_command = apply_profile(command, backend, profile)
    assert cleanup_command == profile_command(command, task)

    output = await run_process(cleanup_command)
    assert output.returncode == 0, output.stderr
    env = json.loads(output.stdout)
    assert env["EXTRA"] == "kept" and env["PATH"] == os.environ["PATH"]
    names = {
        "claude": ("CLAUDE_CONFIG_DIR", "CLAUDE_SECURESTORAGE_CONFIG_DIR"),
        "codex": ("CODEX_HOME",),
        "agy": ("HOME",),
    }[backend]
    assert {env[name] for name in names} == {str(profile)}
    if backend != "agy":
        assert env["HOME"] == str(account_profiles.parent)
    inherited = {name for name, value in env.items() if value == str(daily)}
    assert inherited == (set() if backend == "agy" else AGY_ONLY)
    assert not daily.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("condition", "reason"),
    [
        ("missing", Reason.PROFILE_MISSING),
        ("missing_root", Reason.PROFILE_MISSING),
        ("public", Reason.PROFILE_UNAVAILABLE),
        ("public_root", Reason.PROFILE_UNAVAILABLE),
        ("symlink", Reason.PROFILE_UNAVAILABLE),
        ("symlink_root", Reason.PROFILE_UNAVAILABLE),
        ("file", Reason.PROFILE_UNAVAILABLE),
    ],
)
async def test_unusable_profile_is_rejected_without_changes(
    account_profiles, tmp_path, condition, reason
):
    profile = account_profiles / "claude"
    target = account_profiles if condition.endswith("_root") else profile
    if condition.startswith("public"):
        target.chmod(0o755)
    else:
        target.rename(tmp_path / "elsewhere")
    if condition.startswith("symlink"):
        target.symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    if condition == "file":
        target.touch(mode=0o600)
    before = sorted(tmp_path.rglob("*"))

    access = AccountProfiles()
    for attempt in (
        access.open("claude"),
        access.exclusive(ProfileKey("claude", 0, 0)),
    ):
        with pytest.raises(CleanupError) as rejected:
            async with attempt:
                pytest.fail("Entered an unusable profile")
        assert rejected.value.reason is reason
    with pytest.raises(OSError):
        async with shared(profile):
            pytest.fail("Entered an unusable profile")
    assert sorted(tmp_path.rglob("*")) == before


@pytest.mark.asyncio
async def test_handle_is_private_to_the_process_and_closed_on_body_errors(
    account_profiles,
):
    key = await current_key()
    path = account_profiles / "claude"
    access = AccountProfiles()
    for manager in (access.open("claude"), access.exclusive(key), shared(path)):
        # An error from the body is not a profile failure.
        with pytest.raises(FileNotFoundError, match="from the body"):
            async with manager as profile:
                assert (profile.path, profile.key) == (path, key)
                assert not os.get_inheritable(profile.fd)
                raise FileNotFoundError("from the body")
        with pytest.raises(OSError) as closed:
            os.fstat(profile.fd)
        assert closed.value.errno == errno.EBADF
        assert_unlocked(path)


@pytest.mark.asyncio
async def test_profile_replaced_before_lock_is_not_used(account_profiles):
    key = await current_key()
    old = replace_profile(account_profiles)
    with pytest.raises(CleanupError) as rejected:
        async with AccountProfiles().exclusive(key):
            pytest.fail("Locked a replacement profile")
    assert rejected.value.reason is Reason.PROFILE_CHANGED
    assert_unlocked(old)
    assert_unlocked(account_profiles / "claude")


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["exclusive", "shared"])
async def test_profile_replaced_during_lock_is_not_used(
    account_profiles, monkeypatch, mode
):
    key = await current_key()
    try_lock = profile_lock._try_lock

    def lock_then_replace(fd, operation):
        assert try_lock(fd, operation)
        replace_profile(account_profiles)
        return True

    monkeypatch.setattr(profile_lock, "_try_lock", lock_then_replace)
    if mode == "exclusive":
        manager = AccountProfiles().exclusive(key)
    else:
        manager = shared(account_profiles / "claude")
    with pytest.raises((CleanupError, OSError)) as rejected:
        async with manager:
            pytest.fail("Used the replaced profile")
    if mode == "exclusive":
        assert isinstance(rejected.value, CleanupError)
        assert rejected.value.reason is Reason.PROFILE_CHANGED
    else:
        assert isinstance(rejected.value, OSError)
        assert rejected.value.errno == errno.ESTALE
    assert_unlocked(account_profiles / "claude-old")


@pytest.mark.asyncio
async def test_lock_errors_are_not_reported_as_busy_or_retried(
    account_profiles, monkeypatch
):
    key = await current_key()
    calls = []

    def unsupported(fd, operation):
        calls.append(operation)
        raise OSError(errno.ENOLCK, "No locks available")

    monkeypatch.setattr(profile_lock, "_try_lock", unsupported)
    with pytest.raises(CleanupError) as rejected:
        async with AccountProfiles().exclusive(key):
            pytest.fail("Entered without a lock")
    assert rejected.value.reason is Reason.LOCK_FAILED
    with pytest.raises(OSError) as failed:
        async with asyncio.timeout(5), shared(account_profiles / "claude"):
            pytest.fail("Entered without a lock")
    assert failed.value.errno == errno.ENOLCK
    assert calls == [fcntl.LOCK_EX, fcntl.LOCK_SH]
