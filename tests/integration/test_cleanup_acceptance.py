"""Cleanup of all three backends through the real CLI, with isolated profiles.

Claude Code files are synthetic. The codex and agy commands are fakes that keep
their conversations inside the profile they are given, so a wrong profile finds
nothing. No native harness runs and nothing outside tmp_path is removed.
"""

import asyncio
import fcntl
import json
import os
import pty
import signal
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from uuid import UUID

import pytest
from tasks_stdio import mcp_stdio

DAY = 86_400
WAIT = 20
SECRET = "SECRET title"
# OLD > CHILD is expired. MIXED > MIDDLE > LEAF has one recent descendant.
OLD, CHILD, MIXED, MIDDLE, LEAF, RECENT, LATE = (
    str(UUID(int=number)) for number in range(1, 8)
)
EXPIRED = {OLD, CHILD}
KEPT = {MIXED, MIDDLE, LEAF, RECENT}
NAMES = {"claude": "Claude Code", "codex": "Codex", "agy": "Antigravity CLI"}
STORES = {
    "codex": "codex/sessions/fake.json",
    "agy": "agy/.gemini/antigravity-cli/conversations/fake.json",
}
# The fixture worker waits for a release file when it receives this task.
GATED_TASK = "fixture-interrupted-resume"

NATIVE = r"""
import json, os, sys, time
from datetime import UTC, datetime
from pathlib import Path

CONTROL = Path(__file__).parent
backend, *args = sys.argv[1:]
home = Path(os.environ["CODEX_HOME" if backend == "codex" else "HOME"])
STORE = home / {
    "codex": "sessions/fake.json",
    "agy": ".gemini/antigravity-cli/conversations/fake.json",
}[backend]

def load():
    return json.loads(STORE.read_text())

def log(action, target=None):
    with open(CONTROL / "calls.jsonl", "a") as file:
        file.write(json.dumps([backend, action, target]) + "\n")

def tree(items, root, depth=0):
    found = [(root, depth)]
    for identity, item in items.items():
        if item["parent"] == root:
            found += tree(items, identity, depth + 1)
    return found

def delete(root):
    log("delete", root)
    if (CONTROL / "hold").exists():
        (CONTROL / "held").write_text(str(os.getpid()))
        deadline = time.monotonic() + 20
        while (CONTROL / "hold").exists() and time.monotonic() < deadline:
            time.sleep(0.02)
    if (CONTROL / f"fail-{backend}").exists():
        return None
    items = load()
    gone = [identity for identity, _ in tree(items, root)]
    STORE.write_text(json.dumps({k: v for k, v in items.items() if k not in gone}))
    return gone

def serve_codex():
    def send(message):
        print(json.dumps(message), flush=True)

    for line in sys.stdin:
        message = json.loads(line)
        method, params = message["method"], message.get("params", {})
        if "id" not in message:
            continue
        result = {}
        if method == "initialize":
            result = {"codexHome": str(home)}
        elif method == "thread/list":
            result = {"nextCursor": None, "data": [
                {
                    "id": identity,
                    "parentThreadId": None,
                    "source": {"subAgent": {"thread_spawn": {
                        "parent_thread_id": item["parent"]}}}
                    if item["parent"] else "exec",
                    "updatedAt": int(item["time"]),
                    "status": {"type": "notLoaded"},
                    "ephemeral": False,
                    "preview": item["title"],
                }
                for identity, item in load().items()
                if item["archived"] == params["archived"]
            ]}
        elif method == "thread/delete":
            gone = delete(params["threadId"])
            if gone is None:
                error = {"code": -1, "message": "SECRET native error"}
                send({"id": message["id"], "error": error})
                continue
            for identity in gone:
                send({"method": "thread/deleted", "params": {"threadId": identity}})
        send({"id": message["id"], "result": result})

def stamp(item):
    return datetime.fromtimestamp(item["time"], UTC).strftime("%Y-%m-%d %H:%M")

def preview(items, roots):
    if not roots:
        return print("No conversations matched.")
    rows = [row for root in roots for row in tree(items, root)]
    print(f"Matched {len(roots)} main conversation(s) and {len(rows) - len(roots)} "
          f"subagent(s) to delete ({len(rows) * 40:.1f} KB on disk):")
    print(f"{'ID':<48}{'SIZE':<10}{'MODIFIED':<12}{'ROLE':<10}TITLE")
    for identity, depth in rows:
        name = "   " * (depth - 1) + "└─ " * bool(depth) + identity
        print(f"{name:<48}{'40.0 KB':<10}{stamp(items[identity])[:10]:<12}"
              f"{'subagent' if depth else 'main':<10}{items[identity]['title']}")
    print("\nDry run only; no changes made.")

def run_agy():
    items = load()
    match args[1:]:
        case ["clean", "--older-than", days, "--dry-run"]:
            cutoff = time.time() - int(days[:-1]) * 86_400
            preview(items, [
                root for root, item in items.items()
                if item["parent"] is None
                and all(items[member]["time"] < cutoff for member, _ in tree(items, root))
            ])
        case ["list", "--limit", "0"]:
            if not items:
                return print("No saved conversations.")
            print(f"Saved conversations: {len(items)} (total {len(items) * 40:.1f} KB)")
            print(f"{'ID':<38}{'SIZE':<10}{'MODIFIED':<18}{'STATUS':<8}TITLE")
            for identity, item in items.items():
                print(f"{identity:<38}{'40.0 KB':<10}{stamp(item):<18}{'idle':<8}"
                      f"{item['title']}")
        case ["clean", "--dry-run", root]:
            preview(items, [root])
        case ["clean", "--yes", root]:
            gone = delete(root)
            if gone is None:
                sys.exit("SECRET native error")
            print(f"Deleted {len(gone)} conversation(s), "
                  f"reclaimed {len(gone) * 40:.1f} KB.")
        case _:
            sys.exit(f"Unexpected arguments: {args}")

log(args[0])
serve_codex() if backend == "codex" else run_agy()
"""


def ago(days):
    return time.time() - days * DAY


class Native:
    """The conversations of all backends, and switches for the fake commands."""

    def __init__(self, base, root):
        self.base = base
        self.root = root
        self.control = base / "native"
        self.control.mkdir()
        script = self.control / "native.py"
        script.write_text(NATIVE, encoding="utf-8")
        for backend in STORES:
            command = base / "bin" / backend
            command.write_text(
                f'#!/bin/sh\nexec "{sys.executable}" "{script}" {backend} "$@"\n'
            )
            command.chmod(0o700)

    def enable(self, *backends):
        names = json.dumps(backends)
        (self.root / "config.toml").write_text(f"enabled_backends = {names}\n")

    def write(self, name, days, text=SECRET):
        """Write a file below the simulated account home."""
        path = self.root.parent / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        os.utime(path, (ago(days), ago(days)))
        return path

    def claude_file(self, name, days):
        return self.write(f".drydock-agents/claude/projects/-work/{name}", days)

    def load(self, backend):
        return json.loads((self.root / STORES[backend]).read_text())

    def update(self, backend, identity, days, parent=None, archived=False):
        path = self.root / STORES[backend]
        path.parent.mkdir(parents=True, exist_ok=True)
        items = self.load(backend) if path.exists() else {}
        items[identity] = {
            "time": ago(days),
            "parent": parent,
            "archived": archived,
            "title": SECRET,
        }
        path.write_text(json.dumps(items))

    def ids(self, backend):
        if backend == "claude":
            return {path.stem for path in self.root.glob("claude/projects/*/*.jsonl")}
        return set(self.load(backend))

    @property
    def calls(self):
        path = self.control / "calls.jsonl"
        if not path.exists():
            return []
        return [tuple(json.loads(line)) for line in path.read_text().splitlines()]

    @property
    def deletions(self):
        return [(name, target) for name, action, target in self.calls if target]

    def snapshot(self):
        """Contents and times of everything in the account and workspaces."""
        return {
            str(path): (path.read_bytes(), path.stat().st_mtime_ns)
            for parent in (self.root.parent, self.base / "workspaces")
            for path in parent.rglob("*")
            if path.is_file()
        }


@pytest.fixture
def native(fixture_env, account_profiles):
    data = Native(fixture_env, account_profiles)
    data.enable("claude", "codex", "agy")
    for backend in STORES:
        data.update(backend, OLD, 40)
        data.update(backend, CHILD, 38, OLD)
        data.update(backend, MIXED, 40)
        data.update(backend, MIDDLE, 38, MIXED)
        data.update(backend, LEAF, 1, MIDDLE, archived=backend == "codex")
        data.update(backend, RECENT, 1)
    data.claude_file(f"{OLD}.jsonl", 40)
    data.claude_file(f"{OLD}/subagents/agent.jsonl", 38)
    data.claude_file(f"{OLD}/mcp-tasks/unfinished.json", 38)
    data.claude_file(f"{MIXED}.jsonl", 40)
    data.claude_file(f"{MIXED}/tool-results/output.txt", 1)
    data.claude_file(f"{RECENT}.jsonl", 1)
    # Data that cleanup must never touch, all older than the window.
    data.claude_file(f"{OLD}/unknown/note.txt", 90)
    data.claude_file("memory/MEMORY.md", 90)
    data.write(f".drydock-agents/claude/file-history/{OLD}/snapshot", 90)
    data.write(".drydock-agents/browser/results/drydock-browser-x/output.log", 90)
    data.write(f".claude/projects/-work/{OLD}.jsonl", 90)
    data.write(f".codex/sessions/{OLD}.jsonl", 90)
    data.write(".gemini/antigravity-cli/conversations/fake.json", 90)
    (fixture_env / "workspaces").mkdir(mode=0o700)
    delivered = fixture_env / "workspaces/delivered.txt"
    delivered.write_text("worker output")
    os.utime(delivered, (ago(90), ago(90)))
    return data


class Cleanup:
    """One cleanup process that answers its prompt on a pseudo-terminal."""

    def __init__(self, entry, cwd, *args):
        self.master, terminal = pty.openpty()
        try:
            self.process = subprocess.Popen(
                [*entry, "cleanup", "--older-than", "30d", *args],
                cwd=cwd,
                stdin=terminal,
                stdout=subprocess.PIPE,
                stderr=terminal,
                text=True,
            )
        finally:
            os.close(terminal)
        self.screen = b""
        self.changed = threading.Condition()
        # macOS can block an exiting process until its terminal is drained.
        self.reader = threading.Thread(target=self._read)
        self.reader.start()

    def _read(self):
        while True:
            try:
                data = os.read(self.master, 4096)
            except OSError:  # Linux reports a closed terminal as an error.
                return
            if not data:
                return
            with self.changed:
                self.screen += data
                self.changed.notify_all()

    def wait_for_prompt(self):
        with self.changed:
            assert self.changed.wait_for(lambda: b"[y/N]: " in self.screen, WAIT), (
                self.screen
            )

    def answer(self, text):
        self.wait_for_prompt()
        os.write(self.master, text.encode() + b"\n")

    def finish(self):
        stdout, _ = self.process.communicate(timeout=WAIT)
        self.reader.join(WAIT)
        output = stdout + self.screen.decode()
        assert "SECRET" not in output and "Traceback" not in output, output
        return self.process.returncode, output

    def close(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()
        self.reader.join(WAIT)
        assert self.process.stdout is not None
        self.process.stdout.close()
        os.close(self.master)


@pytest.fixture
def cleanup(native, fixture_entry):
    running = []

    def start(*args):
        running.append(Cleanup(fixture_entry, native.base, *args))
        return running[-1]

    yield start
    for process in running:
        process.close()


def results(backend, candidates=1, left=0, **counts):
    """Return the exact result line that the CLI prints for one backend."""
    noun = "candidate" if candidates == 1 else "candidates"
    outcomes = ", ".join(
        f"{counts.get(name, 0)} {name}"
        for name in ("deleted", "skipped", "failed", "unknown")
    )
    return f"{NAMES[backend]}: {candidates} {noun}, {outcomes}, {left} not processed\n"


def wait_for_path(path):
    deadline = time.monotonic() + WAIT
    while not path.exists():
        assert time.monotonic() < deadline, f"{path.name} did not appear"
        time.sleep(0.02)


def test_dry_run_and_decline_leave_every_backend_unchanged(native, worker_cli, cleanup):
    before = native.snapshot()
    preview = worker_cli("cleanup", "--older-than", "30d", "--dry-run")
    assert preview.returncode == 0, preview.stderr
    text = preview.stdout.decode()
    for name in NAMES.values():
        assert f"{name} 1" in " ".join(text.split())
    assert "SECRET" not in text

    declined = cleanup()
    declined.answer("n")
    code, text = declined.finish()
    assert code == 0 and "Permanently delete 3 conversations?" in text
    assert native.snapshot() == before
    assert not native.deletions


def test_confirmed_cleanup_removes_only_expired_trees_and_is_repeatable(
    native, worker_cli, cleanup
):
    before = native.snapshot()
    process = cleanup()
    process.answer("y")
    code, text = process.finish()
    assert code == 0, text
    for backend in NAMES:
        assert results(backend, deleted=1) in text
    assert native.deletions == [("codex", OLD), ("agy", OLD)]
    assert native.ids("claude") == {MIXED, RECENT}
    assert native.ids("codex") == native.ids("agy") == KEPT

    # Besides the fake stores, exactly the known Claude Code files are gone.
    stores = {str(native.root / name) for name in STORES.values()}
    project = native.root / "claude/projects/-work"
    removed = {
        str(project / name)
        for name in (
            f"{OLD}.jsonl",
            f"{OLD}/subagents/agent.jsonl",
            f"{OLD}/mcp-tasks/unfinished.json",
        )
    }
    after = native.snapshot()
    assert {path: value for path, value in after.items() if path not in stores} == {
        path: value for path, value in before.items() if path not in stores | removed
    }

    # With no candidates left, no terminal is needed.
    again = worker_cli("cleanup", "--older-than", "30d")
    assert again.returncode == 0, again.stderr
    assert b"There is nothing to delete." in again.stdout
    assert native.snapshot() == after
    assert len(native.deletions) == 2


def test_named_backend_is_cleaned_alone_even_when_disabled(native, cleanup):
    native.enable("claude")
    process = cleanup("--backend", "agy")
    process.answer("yes")
    code, text = process.finish()
    assert code == 0 and results("agy", deleted=1) in text
    assert native.ids("agy") == KEPT
    assert {backend for backend, _, _ in native.calls} == {"agy"}
    assert OLD in native.ids("claude") and EXPIRED <= native.ids("codex")


def test_failed_and_missing_backends_do_not_stop_the_others(native, cleanup):
    (native.control / "fail-codex").touch()
    agy = native.base / "bin/agy"
    agy.rename(native.control / "agy")
    process = cleanup()
    process.answer("y")
    code, text = process.finish()
    assert code == 1
    assert results("claude", deleted=1) in text
    assert results("codex", failed=1) in text
    assert "Items removed: 0, remaining: 2." in text
    assert f"{NAMES['agy']}: not scanned" in text
    assert OLD not in native.ids("claude")
    assert EXPIRED <= native.ids("codex") and EXPIRED <= native.ids("agy")

    # A new preview picks up exactly what was left.
    (native.control / "fail-codex").unlink()
    (native.control / "agy").rename(agy)
    process = cleanup()
    process.answer("y")
    code, text = process.finish()
    assert code == 0 and "Permanently delete 2 conversations?" in text
    assert native.ids("codex") == native.ids("agy") == KEPT


def test_concurrent_cleanups_delete_each_conversation_once(native, cleanup):
    hold = native.control / "hold"
    hold.touch()
    first, second = cleanup(), cleanup()
    first.wait_for_prompt()
    second.wait_for_prompt()  # Both previews now contain the same conversations.
    first.answer("y")
    wait_for_path(native.control / "held")  # The first one is deleting in Codex.
    # The second one must fail at once there, then reach agy before the first.
    # Its agy deletion waits on the same switch, so release it when both wait.
    second.answer("y")
    deadline = time.monotonic() + WAIT
    while ("agy", OLD) not in native.deletions:
        assert time.monotonic() < deadline, native.calls
        time.sleep(0.02)
    hold.unlink()
    (first_code, first_text), (second_code, second_text) = (
        first.finish(),
        second.finish(),
    )
    assert results("claude", deleted=1) in first_text
    assert results("codex", deleted=1) in first_text
    assert results("claude", skipped=1) in second_text
    assert results("codex", left=1) in second_text
    assert "The worker profile is in use." in second_text
    assert results("agy", deleted=1) in second_text
    # Depending on timing, the first one finds agy locked or already clean.
    assert (
        results("agy", left=1) in first_text or results("agy", skipped=1) in first_text
    )
    assert first_code == second_code == 1
    assert native.deletions == [("codex", OLD), ("agy", OLD)]


def test_interrupt_keeps_finished_work_and_releases_the_profile(
    native, cleanup, assert_reaped
):
    hold = native.control / "hold"
    hold.touch()
    process = cleanup()
    process.answer("y")
    held = native.control / "held"
    wait_for_path(held)
    process.process.send_signal(signal.SIGINT)
    code, text = process.finish()
    assert code == 130
    assert results("claude", deleted=1) in text
    assert results("codex", unknown=1) in text
    assert results("agy", left=1) in text
    assert_reaped(int(held.read_text()))
    assert native.deletions == [("codex", OLD)]
    assert EXPIRED <= native.ids("codex") and EXPIRED <= native.ids("agy")

    hold.unlink()
    process = cleanup()
    process.answer("y")
    code, text = process.finish()
    assert code == 0, text
    assert native.ids("codex") == native.ids("agy") == KEPT


@contextmanager
def exclusive(directory):
    """Hold the lock that a running cleanup holds on this profile."""
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


@asynccontextmanager
async def dispatcher(interface, entry, cwd):
    """Yield begin(), which returns once the runner selected the backend.

    The runner asks for the profile lock right after that. Await the returned
    function for the structured result.
    """
    if interface == "mcp":
        async with mcp_stdio(entry, cwd) as mcp:

            async def begin(operation, task, **binding):
                handle = await mcp.call_task(
                    operation, task=task, backend="claude", **binding
                )
                params = {"taskId": handle["taskId"]}
                async with asyncio.timeout(WAIT):
                    while True:
                        state = (await mcp.request("tasks/get", params))["result"]
                        if state["status"] != "working" or state.get("statusMessage"):
                            break
                        await asyncio.sleep(0.02)

                async def finish():
                    state = await mcp.terminal(handle, timeout=WAIT)
                    return state["result"]["structuredContent"]

                return finish

            yield begin
        return

    processes = []

    async def begin(operation, task, **binding):
        options = [
            part
            for name, value in binding.items()
            for part in (f"--{name.replace('_', '-')}", value)
        ]
        process = await asyncio.create_subprocess_exec(
            *entry,
            operation,
            "--backend",
            "claude",
            "--json",
            "--progress",
            *options,
            cwd=cwd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        processes.append(process)
        assert process.stdin is not None and process.stderr is not None
        process.stdin.write(task.encode())
        process.stdin.close()
        async with asyncio.timeout(WAIT):
            line = await process.stderr.readline()
        assert line == b"Backend: Claude Code\n"

        async def finish():
            async with asyncio.timeout(WAIT):
                stdout, _ = await process.communicate()
            return json.loads(stdout)

        return finish

    try:
        yield begin
    finally:
        for process in processes:
            if process.returncode is None:
                process.kill()
                await process.wait()


def session_of(result):
    assert result["status"] == "completed", result
    return {name: result[name] for name in ("session_id", "workspace")}


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["start", "resume"])
@pytest.mark.parametrize("interface", ["cli", "mcp"])
async def test_dispatch_and_cleanup_exclude_each_other(
    native, cleanup, fixture_entry, monkeypatch, interface, operation
):
    gate = native.base / "gate"
    gate.mkdir()
    monkeypatch.setenv("FIXTURE_RECOVERY_DIR", str(gate))
    async with dispatcher(interface, fixture_entry, native.base) as begin:
        binding = {}
        if operation == "resume":
            binding = session_of(await (await begin("start", "first round"))())
        launches = gate / "launches"
        before = launches.read_text() if launches.exists() else ""

        with exclusive(native.root / "claude"):
            finish = await begin(operation, GATED_TASK, **binding)
            await asyncio.sleep(0.5)
            assert (launches.read_text() if launches.exists() else "") == before
        async with asyncio.timeout(WAIT):
            while not list(gate.glob("ready-*")):
                await asyncio.sleep(0.02)

        # Dispatch alone never scans or deletes.
        assert native.calls == []
        assert OLD in native.ids("claude")

        process = cleanup()
        await asyncio.to_thread(process.answer, "y")
        code, text = await asyncio.to_thread(process.finish)
        assert code == 1
        assert results("claude", left=1) in text
        assert results("codex", deleted=1) in text
        assert results("agy", deleted=1) in text
        assert OLD in native.ids("claude")

        (gate / "release").touch()
        session_of(await finish())

    process = cleanup()
    await asyncio.to_thread(process.answer, "y")
    code, text = await asyncio.to_thread(process.finish)
    assert code == 0, text
    assert native.ids("claude") == {MIXED, RECENT}


@pytest.mark.asyncio
async def test_activity_during_confirmation_narrows_the_approved_cleanup(
    native, cleanup, fixture_entry, monkeypatch
):
    monkeypatch.setenv("FIXTURE_SESSION_CONTINUATION", "1")
    async with dispatcher("cli", fixture_entry, native.base) as cli:
        session = session_of(await (await cli("start", "first round"))())
        transcript = native.claude_file(f"{session['session_id']}.jsonl", 40)
        process = cleanup()
        await asyncio.to_thread(process.wait_for_prompt)

        # Cleanup holds no lock here, so the resumed round finishes normally.
        async with dispatcher("mcp", fixture_entry, native.base) as mcp:
            resumed = await (await mcp("resume", "follow-up", **session))()
        assert session_of(resumed) == session
        os.utime(transcript)  # The fixture worker does not write a transcript.
        native.update("codex", CHILD, 1, OLD)
        native.update("agy", LATE, 60)

        await asyncio.to_thread(process.answer, "y")
        code, text = await asyncio.to_thread(process.finish)
        assert code == 1
        assert results("claude", candidates=2, deleted=1, skipped=1) in text
        assert results("codex", skipped=1) in text
        assert results("agy", deleted=1) in text
        assert native.ids("claude") == {MIXED, RECENT, session["session_id"]}
        assert native.ids("codex") == EXPIRED | KEPT
        assert native.ids("agy") == {LATE} | KEPT  # It was not in the preview.
        assert native.deletions == [("agy", OLD)]

        again = await (await cli("resume", "after cleanup", **session))()
        assert session_of(again) == session
