"""The cleanup command in a real process, with isolated profiles.

Most tests replace the cleaners with scripted ones that only write a log. The
Claude tests delete synthetic files inside the temporary account.
"""

import errno
import json
import os
import pty
import re
import select
import subprocess
import sys
import termios
import time
from uuid import UUID

import pytest
from rich.text import Text

from drydock_agents.adapters import BACKENDS, CLEANERS
from drydock_agents.adapters.agy.cleanup import AgyCleaner
from drydock_agents.adapters.claude.cleanup import ClaudeCleaner
from drydock_agents.adapters.codex.cleanup import CodexCleaner

SECRET = "SECRET-title-and-native-output"
PROMPT = "[y/N]: "
YES = (PROMPT, b"yes\n")
CTRL_C = b"\x03"
DELETED = {"outcome": "deleted"}
DAY = 86_400

# Runs the shared fixture entry after replacing the cleaners and logging their use.
ENTRY = """
import asyncio, fcntl, json, os, sys, termios
from uuid import UUID

sys.path.insert(0, os.environ["FIXTURE_DIRECTORY"])
import cli_entry
from drydock_agents.core.cleanup import Candidate, GroupResult, Notice, Plan
from drydock_agents.core.discovery import Discovery
from drydock_agents.interfaces import cli

SECRET = os.environ["FIXTURE_SECRET"]


def log(*values):
    with open(os.environ["FIXTURE_CLEANUP_LOG"], "a") as file:
        print(*values, file=file)


async def wait(marker):
    print(marker, file=sys.stderr, flush=True)
    await asyncio.sleep(60)


class FixtureCleaner:
    def __init__(self, backend, spec):
        self.backend, self.spec = backend, spec

    async def scan(self, profile, window):
        log("scan", self.backend)
        if self.spec == "broken":
            raise RuntimeError(SECRET)
        if self.spec == "hang":
            await wait("SCANNING")
        groups = tuple(
            Candidate(
                UUID(int=number), frozenset({UUID(int=number)}),
                window.cutoff_ns - 1, size, SECRET,
            )
            for number, (size, _) in enumerate(self.spec, 1)
        )
        notice = Notice(self.backend, "recent", 2, incomplete=False)
        return Plan(profile.key, window, groups, (notice,))

    async def execute(self, profile, plan):
        for group, (_, action) in zip(plan.groups, self.spec, strict=True):
            log("delete", self.backend, group.root.int)
            if action == "raise":
                raise RuntimeError(SECRET)
            if action in ("hang", "hang twice"):
                try:
                    await wait("DELETING")
                except asyncio.CancelledError:
                    if action == "hang twice":
                        try:
                            await wait("STOPPING")
                        except asyncio.CancelledError:
                            pass
                    yield GroupResult(group.root, "unknown", "interrupted")
                    raise
            yield GroupResult(group.root, **action)


locate = Discovery._locate


def record_locate(self, backend):
    log("discover", backend)
    return locate(self, backend)


Discovery._locate = record_locate
if specs := json.loads(os.environ.get("FIXTURE_CLEANERS", "null")):
    cli.CLEANERS = {
        name: lambda name=name, spec=spec: FixtureCleaner(name, spec)
        for name, spec in specs.items()
    }
if os.environ.get("FIXTURE_TERMINAL"):
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)  # Let the terminal turn ^C into SIGINT.
cli_entry.main()
"""


class CleanupCli:
    def __init__(self, directory, monkeypatch):
        self.directory = directory
        self.log = directory / "cleanup.log"
        self.monkeypatch = monkeypatch
        entry = directory / "cleanup_entry.py"
        entry.write_text(ENTRY)
        self.argv = [sys.executable, str(entry)]
        fixtures = os.path.join(os.path.dirname(__file__), "../fixtures")
        monkeypatch.setenv("FIXTURE_DIRECTORY", os.path.abspath(fixtures))
        monkeypatch.setenv("FIXTURE_SECRET", SECRET)
        monkeypatch.setenv("FIXTURE_CLEANUP_LOG", str(self.log))
        monkeypatch.delenv("FORCE_COLOR", raising=False)
        self.use(codex=[], claude=[[1024, DELETED]], agy=[])

    def use(self, **specs):
        self.monkeypatch.setenv("FIXTURE_CLEANERS", json.dumps(specs))

    def use_real_cleaners(self):
        self.monkeypatch.delenv("FIXTURE_CLEANERS")

    def events(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def run(self, *args, stdin=None):
        """Run without a terminal. Return the exit code, stdout and stderr."""
        options = {"stdin": subprocess.DEVNULL} if stdin is None else {"input": stdin}
        result = subprocess.run(
            [*self.argv, *args],
            cwd=self.directory,
            capture_output=True,
            check=False,
            timeout=15,
            **options,
        )
        stdout, stderr = result.stdout.decode(), result.stderr.decode()
        assert SECRET not in stdout + stderr
        assert "Traceback" not in stderr, stderr
        return result.returncode, stdout, stderr

    def run_terminal(self, *args, steps=(), typed_ahead=b"", stdout=None):
        """Run on a pseudoterminal. Send the keys of each step after its text."""
        master, terminal = pty.openpty()
        try:
            termios.tcsetwinsize(terminal, (40, 200))
            if typed_ahead:
                os.write(master, typed_ahead)
            process = subprocess.Popen(
                [*self.argv, "cleanup", *args],
                cwd=self.directory,
                env=os.environ | {"TERM": "xterm-256color", "FIXTURE_TERMINAL": "1"},
                stdin=terminal,
                stdout=terminal if stdout is None else stdout,
                stderr=terminal,
                start_new_session=True,
            )
            os.close(terminal)
            terminal = None
            try:
                output = self._converse(master, steps)
                code = process.wait(timeout=5)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
        finally:
            os.close(master)
            if terminal is not None:
                os.close(terminal)
        assert SECRET not in output
        assert "Traceback" not in output, output
        return code, Text.from_ansi(output).plain

    @staticmethod
    def _converse(master, steps):
        output = bytearray()
        searched = 0
        pending = list(steps)
        deadline = time.monotonic() + 15
        while True:
            remaining = max(0, deadline - time.monotonic())
            ready, _, _ = select.select([master], [], [], remaining)
            assert ready, output.decode(errors="replace")
            try:
                chunk = os.read(master, 4096)
            except OSError as exc:
                if exc.errno != errno.EIO:
                    raise
                break
            if not chunk:
                break
            output.extend(chunk)
            if pending:
                found = output.find(pending[0][0].encode(), searched)
                if found >= 0:
                    searched = found + len(pending[0][0])
                    os.write(master, pending.pop(0)[1])
        text = output.decode(errors="replace").replace("\r\n", "\n")
        assert not pending, text
        return text


@pytest.fixture
def cleanup_cli(fixture_env, monkeypatch):
    return CleanupCli(fixture_env, monkeypatch)


def enable(account_profiles, *backends):
    path = account_profiles / "config.toml"
    path.write_text(f"enabled_backends = {json.dumps(backends)}\n")


def flat(text):
    """Undo wrapping and table borders."""
    return " ".join(Text.from_ansi(text).plain.replace("│", " ").split())


def test_help_explains_the_age_without_a_profile_or_discovery(
    cleanup_cli, fixture_env, monkeypatch
):
    monkeypatch.setenv("FIXTURE_ACCOUNT_HOME", str(fixture_env / "absent"))
    code, stdout, _ = cleanup_cli.run("--help")
    assert code == 0
    assert "Requires --older-than, for example 7d." in flat(stdout)

    code, stdout, _ = cleanup_cli.run("cleanup", "--help")
    text = flat(stdout)
    assert code == 0
    for expected in (
        "--older-than <Nd>",
        "[required]",
        "strictly older than 7 x 24 hours",
        "Required even with --dry-run",
        "dry-worker cleanup --older-than 7d --dry-run",
        "dry-worker cleanup --backend claude --older-than 30d",
        "cannot be resumed",
    ):
        assert expected in text
    assert not cleanup_cli.events()
    assert not (fixture_env / "absent").exists()


@pytest.mark.parametrize("preview", [False, True], ids=("run", "preview"))
@pytest.mark.parametrize(
    "age",
    [
        pytest.param((), id="missing-option"),
        pytest.param(("--older-than",), id="missing-value"),
        *(
            pytest.param(("--older-than", value), id=name)
            for name, value in {
                "empty": "",
                "zero": "0d",
                "negative": "-1d",
                "no-unit": "7",
                "fraction": "1.5d",
                "hours": "24h",
                "leading-zero": "07d",
                "non-ascii": "７d",
                "overflow": "99999999d",
                "long-overflow": "9" * 5000 + "d",
            }.items()
        ),
    ],
)
def test_invalid_age_exits_before_scanning(cleanup_cli, account_profiles, preview, age):
    enable(account_profiles, "claude")
    code, stdout, stderr = cleanup_cli.run(
        "cleanup", *(["--dry-run"] if preview else []), *age
    )
    assert code == 2
    assert not stdout
    assert "[invalid_cli_usage]" in stderr
    assert re.search(r"--older-than (7|30)d\b", flat(stderr))
    assert "cleanup --help" in flat(stderr)
    assert not cleanup_cli.events()


def test_unknown_options_and_backends_exit_before_scanning(cleanup_cli):
    age = ("--older-than", "30d")
    code, _, stderr = cleanup_cli.run("cleanup", *age, "--backend", "other")
    assert code == 2
    assert "--backend must be one of: codex, claude, agy." in flat(stderr)
    # There is deliberately no way to skip the confirmation.
    code, _, stderr = cleanup_cli.run("cleanup", *age, "--yes")
    assert code == 2 and "No such option: --yes" in flat(stderr)
    assert not cleanup_cli.events()


def test_backend_selection(cleanup_cli, account_profiles, monkeypatch):
    preview = ("cleanup", "--older-than", "30d", "--dry-run")

    # Existing profile directories alone do not select a backend.
    code, _, stderr = cleanup_cli.run(*preview)
    assert code == 2
    assert "Name one with --backend" in flat(stderr)
    assert not cleanup_cli.events()

    enable(account_profiles, "claude", "codex")
    assert cleanup_cli.run(*preview)[0] == 0
    assert cleanup_cli.events() == ["scan claude", "scan codex"]

    cleanup_cli.log.unlink()
    assert cleanup_cli.run(*preview, "--backend", "agy")[0] == 0
    assert cleanup_cli.events() == ["scan agy"]

    cleanup_cli.log.unlink()
    monkeypatch.setenv("DRY_WORKER_BACKENDS", "codex")
    assert cleanup_cli.run(*preview)[0] == 0
    assert cleanup_cli.events() == ["scan codex"]

    cleanup_cli.log.unlink()
    monkeypatch.setenv("DRY_WORKER_BACKENDS", "")
    assert cleanup_cli.run(*preview)[0] == 2
    assert not cleanup_cli.events()


def test_worker_cannot_start_cleanup(cleanup_cli, monkeypatch):
    monkeypatch.setenv("DRY_WORKER_DEPTH", "1")
    code, _, stderr = cleanup_cli.run(
        "cleanup", "--older-than", "30d", "--backend", "claude"
    )
    assert code == 2 and "recursive_dispatch" in stderr
    assert not cleanup_cli.events()


def test_factories_resolve_each_executable_when_called(fixture_env, monkeypatch):
    monkeypatch.setenv("DRY_WORKER_BACKENDS", "")
    assert CLEANERS.keys() == BACKENDS.keys()
    (fixture_env / "bin/claude").unlink()
    assert isinstance(CLEANERS["claude"](), ClaudeCleaner)
    for backend in ("codex", "agy"):
        executable = fixture_env / "bin" / backend
        executable.write_text("#!/bin/sh\nexit 1\n")
        executable.chmod(0o700)
    codex, agy = CLEANERS["codex"](), CLEANERS["agy"]()
    assert isinstance(codex, CodexCleaner) and isinstance(agy, AgyCleaner)
    assert codex.executable == str(fixture_env / "bin/codex")
    assert agy._executable == str(fixture_env / "bin/agy")


def test_missing_native_cli_does_not_stop_other_backends(cleanup_cli, account_profiles):
    cleanup_cli.use_real_cleaners()
    enable(account_profiles, "codex", "claude")
    code, stdout, stderr = cleanup_cli.run(
        "cleanup", "--older-than", "30d", "--dry-run"
    )
    assert code == 1
    assert "Codex not scanned" in flat(stdout)
    assert "The backend is not available for cleanup." in stdout
    assert "Claude Code 0" in flat(stdout)
    assert "could not be checked" in stderr
    assert "discover codex" in cleanup_cli.events()


def test_one_confirmation_covers_every_previewed_backend(cleanup_cli, account_profiles):
    cleanup_cli.use(
        codex=[[None, DELETED]],
        claude=[[1536, DELETED | {"removed_items": 2, "reported_bytes": 1536}]],
        agy=[[4096, DELETED | {"removed_items": 3, "reported_bytes": 4096}]],
    )
    enable(account_profiles, "codex", "claude", "agy")
    code, output = cleanup_cli.run_terminal("--older-than", "30d", steps=[YES])
    assert code == 0, output
    assert output.count(PROMPT) == 1
    shown, _, results = output.partition(PROMPT)
    for expected in (
        "(30 days ago)",
        "Harness To delete Kept (recent) Est. size Source",
        "Codex 1 2 Unknown",
        "Claude Code 1 2 1.5 KiB logical file size",
        "Antigravity CLI 1 2 4.0 KiB native-reported",
        "Known size 5.5 KiB · size unknown for 1 conversation",
        "cannot be resumed",
        "local MCP task data",
        "Do not run the native CLIs",
        "Permanently delete 3 conversations?",
    ):
        assert expected in flat(shown)
    counts = "1 candidate, 1 deleted, 0 skipped, 0 failed, 0 unknown, 0 not processed"
    for name in ("Codex", "Claude Code", "Antigravity CLI"):
        assert f"{name}: {counts}" in results
    assert "removed: 2 files" in results
    assert "removed data: 1.5 KiB (logical file size)" in results
    assert "removed data: size unknown" in results
    assert cleanup_cli.events() == [
        "scan codex",
        "scan claude",
        "scan agy",
        "delete codex 1",
        "delete claude 1",
        "delete agy 1",
    ]


@pytest.mark.parametrize("answer", [b"\n", b"n\n", b"N\n"])
def test_declining_deletes_nothing(cleanup_cli, answer):
    code, output = cleanup_cli.run_terminal(
        "--older-than", "30d", "--backend", "claude", steps=[(PROMPT, answer)]
    )
    assert code == 0, output
    assert "Declined. Nothing was deleted." in output
    assert cleanup_cli.events() == ["scan claude"]


def test_other_answers_are_asked_again(cleanup_cli):
    code, output = cleanup_cli.run_terminal(
        "--older-than",
        "30d",
        "--backend",
        "claude",
        steps=[(PROMPT, b"yep\n"), ("Enter y or n.", b""), (PROMPT, b"Y\n")],
    )
    assert code == 0, output
    assert output.count(PROMPT) == 2
    assert cleanup_cli.events() == ["scan claude", "delete claude 1"]


def test_keys_typed_before_the_preview_are_not_an_answer(cleanup_cli):
    code, output = cleanup_cli.run_terminal(
        "--older-than",
        "30d",
        "--backend",
        "claude",
        typed_ahead=b"yes\n",
        steps=[(PROMPT, b"\n")],
    )
    assert code == 0, output
    assert "Declined." in output
    assert cleanup_cli.events() == ["scan claude"]


@pytest.mark.parametrize("answer", [b"\x04", b"y\x04\x04"], ids=("empty", "partial"))
def test_end_of_input_is_not_a_confirmation(cleanup_cli, answer):
    code, output = cleanup_cli.run_terminal(
        "--older-than", "30d", "--backend", "claude", steps=[(PROMPT, answer)]
    )
    assert code == 1, output
    assert "Nothing was deleted." in output
    assert cleanup_cli.events() == ["scan claude"]


@pytest.mark.parametrize("stdin", [None, b"yes\n"], ids=("eof", "piped-yes"))
def test_confirmation_needs_a_terminal(cleanup_cli, stdin):
    code, stdout, stderr = cleanup_cli.run(
        "cleanup", "--older-than", "30d", "--backend", "claude", stdin=stdin
    )
    assert code == 1
    assert "1 conversation to delete" in stdout
    assert "Nothing was deleted." in stderr and "interactive terminal" in stderr
    assert PROMPT not in stdout + stderr
    assert cleanup_cli.events() == ["scan claude"]


def test_redirected_stdout_keeps_the_question_on_the_terminal(cleanup_cli, fixture_env):
    with (fixture_env / "output.txt").open("wb") as file:
        code, terminal = cleanup_cli.run_terminal(
            "--older-than", "30d", "--backend", "claude", steps=[YES], stdout=file
        )
    assert code == 0, terminal
    assert "Cleanup preview" in terminal and "local MCP task data" in terminal
    assert "Permanently delete 1 conversation? They cannot be resumed." in terminal
    saved = (fixture_env / "output.txt").read_text()
    assert "Cleanup preview" in saved and "1 deleted" in saved
    assert PROMPT not in saved


def test_preview_and_empty_scans_do_not_ask(cleanup_cli):
    code, output = cleanup_cli.run_terminal(
        "--older-than", "30d", "--backend", "claude", "--dry-run"
    )
    assert code == 0 and PROMPT not in output, output
    assert "Claude Code 1 2 1.0 KiB" in flat(output)
    assert "Dry run. Nothing was deleted." in output
    code, output = cleanup_cli.run_terminal("--older-than", "30d", "--backend", "agy")
    assert code == 0 and PROMPT not in output, output
    assert "No matching conversations." in output
    assert "There is nothing to delete." in output
    assert cleanup_cli.events() == ["scan claude", "scan agy"]


def test_ctrl_c_at_the_prompt_deletes_nothing(cleanup_cli):
    code, output = cleanup_cli.run_terminal(
        "--older-than", "30d", "--backend", "claude", steps=[(PROMPT, CTRL_C)]
    )
    assert code == 130, output
    assert "Interrupted. Nothing was deleted." in output
    assert cleanup_cli.events() == ["scan claude"]


def test_ctrl_c_during_the_scan_skips_the_remaining_backends(
    cleanup_cli, account_profiles
):
    cleanup_cli.use(codex="hang", claude=[[1, DELETED]])
    enable(account_profiles, "codex", "claude")
    code, output = cleanup_cli.run_terminal(
        "--older-than", "30d", steps=[("SCANNING", CTRL_C)]
    )
    assert code == 130, output
    assert "Interrupted. Nothing was deleted." in output
    assert PROMPT not in output
    assert cleanup_cli.events() == ["scan codex"]


@pytest.mark.parametrize("action", ["hang", "hang twice"])
def test_ctrl_c_during_deletion_reports_finished_and_unknown_groups(
    cleanup_cli, account_profiles, action
):
    cleanup_cli.use(
        claude=[[1, DELETED], [1, action], [1, DELETED]], agy=[[1, DELETED]]
    )
    enable(account_profiles, "claude", "agy")
    steps = [YES, ("DELETING", CTRL_C)]
    if action == "hang twice":
        steps.append(("STOPPING", CTRL_C))
    code, output = cleanup_cli.run_terminal("--older-than", "30d", steps=steps)
    assert code == 130, output
    assert "Cleanup was interrupted." in output
    assert (
        "Claude Code: 3 candidates, 1 deleted, 0 skipped, 0 failed, 1 unknown, "
        "1 not processed"
    ) in output
    assert (
        "Antigravity CLI: 1 candidate, 0 deleted, 0 skipped, 0 failed, 0 unknown, "
        "1 not processed"
    ) in output
    assert cleanup_cli.events()[2:] == ["delete claude 1", "delete claude 2"]


def test_mixed_outcomes_are_reported_for_each_backend(cleanup_cli, account_profiles):
    cleanup_cli.use(
        codex=[[None, "raise"]],
        claude=[
            [
                1024,
                DELETED
                | {"removed_items": 2, "remaining_items": 0, "reported_bytes": 1024},
            ],
            [10, {"outcome": "skipped", "reason": "changed"}],
            [
                10,
                {
                    "outcome": "failed",
                    "reason": "partially_deleted",
                    "removed_items": 1,
                    "remaining_items": 2,
                    "reported_bytes": 512,
                },
            ],
        ],
        agy=[
            [None, {"outcome": "unknown", "reason": "result_unknown"}],
            [2048, DELETED],
        ],
    )
    enable(account_profiles, "codex", "claude", "agy")
    code, output = cleanup_cli.run_terminal("--older-than", "30d", steps=[YES])
    assert code == 1, output
    for expected in (
        "size unknown for 2 conversations",
        "Codex: 1 candidate, 0 deleted, 0 skipped, 0 failed, 0 unknown, 1 not processed",
        "Cleanup stopped early.",
        "Claude Code: 3 candidates, 1 deleted, 1 skipped, 1 failed, 0 unknown, "
        "0 not processed",
        "removed: 3 files",
        "removed data: 1.5 KiB (logical file size)",
        "skipped (1): The conversation changed after the preview.",
        f"failed {UUID(int=3)}: Only part of the conversation was deleted. "
        "Items removed: 1, remaining: 2.",
        "Antigravity CLI: 2 candidates, 0 deleted, 0 skipped, 0 failed, 1 unknown, "
        "1 not processed",
        f"unknown {UUID(int=1)}: The deletion result could not be confirmed.",
        "Cleanup is not complete.",
    ):
        assert expected in output
    assert "delete agy 2" not in cleanup_cli.events()


def test_scan_failure_stays_visible_and_sets_the_exit_code(
    cleanup_cli, account_profiles
):
    cleanup_cli.use(codex="broken", claude=[[1, DELETED]])
    enable(account_profiles, "codex", "claude")
    code, stdout, stderr = cleanup_cli.run(
        "cleanup", "--older-than", "30d", "--dry-run"
    )
    assert code == 1
    assert "Codex not scanned" in flat(stdout)
    assert "warning: The conversations could not be scanned." in stdout
    assert "Claude Code 1 2 1 B" in flat(stdout)
    assert "could not be checked" in stderr

    code, output = cleanup_cli.run_terminal(
        "--older-than", "30d", steps=[(PROMPT, b"n\n")]
    )
    assert code == 1 and "Declined." in output, output

    code, output = cleanup_cli.run_terminal("--older-than", "30d", steps=[YES])
    assert code == 1, output
    assert "Codex: not scanned" in output.partition(PROMPT)[2]
    assert "Claude Code: 1 candidate, 1 deleted" in output


def test_real_claude_files_are_previewed_then_deleted(cleanup_cli, account_profiles):
    cleanup_cli.use_real_cleaners()
    enable(account_profiles, "claude")
    project = account_profiles / "claude/projects" / SECRET
    (project / "memory").mkdir(parents=True)
    note = project / "memory/note.md"
    note.write_text(SECRET)
    paths = {}
    for name, age in {"old": 40, "recent": 2}.items():
        path = paths[name] = project / f"{UUID(int=age)}.jsonl"
        path.write_text(SECRET)
        modified = time.time() - age * DAY
        os.utime(path, (modified, modified))

    code, stdout, _ = cleanup_cli.run("cleanup", "--older-than", "30d", "--dry-run")
    assert code == 0
    size = f"{len(SECRET)} B (logical file size)"
    assert f"Claude Code 1 1 {len(SECRET)} B logical file size" in flat(stdout)
    assert "Shared file history is kept." in stdout
    _, stdout, _ = cleanup_cli.run("cleanup", "--older-than", "1d", "--dry-run")
    assert "Claude Code 2 0" in flat(stdout)
    assert all(path.exists() for path in paths.values())

    code, output = cleanup_cli.run_terminal("--older-than", "30d", steps=[YES])
    assert code == 0, output
    assert "Claude Code: 1 candidate, 1 deleted" in output
    assert f"removed data: {size}" in output
    assert not paths["old"].exists()
    assert paths["recent"].exists() and note.exists()

    code, stdout, _ = cleanup_cli.run("cleanup", "--older-than", "30d")
    assert code == 0 and "There is nothing to delete." in stdout
