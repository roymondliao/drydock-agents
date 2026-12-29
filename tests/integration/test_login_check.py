"""`init --check` asks each native CLI about its dedicated profile."""

import pytest
from test_worker_profiles import profile_workers  # noqa: F401

ALL = "claude,codex,agy"


@pytest.fixture
def check(worker_cli, profile_workers, monkeypatch):  # noqa: F811
    def run(*args, enabled=ALL):
        monkeypatch.setenv("DRY_WORKER_BACKENDS", enabled)
        result = worker_cli("init", *(args or ("--check",)))
        text = result.stdout.decode() + result.stderr.decode()
        assert "private@example.org" not in text
        return result.returncode, result.stdout.decode().splitlines(), text

    return run


def snapshot(root):
    return {p: p.stat().st_mtime_ns for p in root.rglob("*")}


def test_reports_each_enabled_worker_without_changes(check, profile_workers):  # noqa: F811
    for backend in ("claude", "agy"):
        (profile_workers / backend / "fixture-auth").touch()
    before = snapshot(profile_workers)

    code, lines, _ = check()

    assert code == 1
    assert sorted(lines) == [
        "agy: signed in",
        "claude: signed in",
        "codex: not signed in. Run dry-worker init and choose login.",
    ]
    assert snapshot(profile_workers) == before


def test_succeeds_only_when_every_enabled_worker_is_signed_in(check, profile_workers):  # noqa: F811
    (profile_workers / "claude" / "fixture-auth").touch()

    assert check(enabled="claude")[:2] == (0, ["claude: signed in"])


def test_unclear_answer_is_not_reported_as_signed_out(check, monkeypatch):
    monkeypatch.setenv("FIXTURE_STATUS_UNCLEAR", "agy")

    code, lines, _ = check(enabled="agy")

    assert code == 1 and lines[0].startswith("agy: could not check")


def test_missing_cli_and_profile_do_not_stop_the_others(
    check,
    fixture_env,
    profile_workers,  # noqa: F811
):
    (fixture_env / "bin" / "codex").unlink()
    (profile_workers / "agy" / "fixture-defaults.json").unlink()
    (profile_workers / "agy").rmdir()
    (profile_workers / "claude" / "fixture-auth").touch()

    code, lines, text = check()

    assert code == 1
    assert sorted(lines) == [
        "agy: could not check",
        "claude: signed in",
        "codex: could not check",
    ]
    assert "[backend_unavailable]" in text and "[worker_profile_missing]" in text
    assert not (profile_workers / "agy").exists()


def test_named_backend_is_checked_alone_even_when_disabled(check, profile_workers):  # noqa: F811
    (profile_workers / "agy" / "fixture-auth").touch()

    assert check("--check", "--backend", "agy", enabled="codex")[:2] == (
        0,
        ["agy: signed in"],
    )


@pytest.mark.parametrize(
    ("args", "enabled", "reason"),
    (
        (("--check", "--backend", "other"), ALL, "--backend must be one of"),
        (("--backend", "agy"), ALL, "--backend needs --check"),
        (("--check",), "", "No backends are enabled"),
    ),
)
def test_unusable_selection_is_rejected(check, args, enabled, reason):
    code, lines, text = check(*args, enabled=enabled)

    assert (code, lines) == (2, [])
    assert reason in text and "dry-worker init --help" in text
