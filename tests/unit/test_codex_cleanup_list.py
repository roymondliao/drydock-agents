"""Codex thread listing against a fake app-server. The real Codex never runs."""

import asyncio
import json
import os
import shlex
import sys
from pathlib import Path
from uuid import UUID

import pytest

from drydock_agents.adapters.codex import cleanup as codex_cleanup
from drydock_agents.adapters.codex import cleanup_protocol
from drydock_agents.adapters.codex.cleanup import CodexCleaner
from drydock_agents.adapters.codex.cleanup_protocol import ThreadRecord, build_groups
from drydock_agents.core.cleanup import (
    NS_PER_DAY,
    NS_PER_SECOND,
    CleanupError,
    Notice,
    ProfileHandle,
    ProfileKey,
    Reason,
    interval_end_ns,
    parse_window,
)

NOW = 1_797_500_000
WINDOW = parse_window("30d", NOW * NS_PER_SECOND)
SECRET = "SECRET prompt /private/path"
A, B, C, D, E = (UUID(int=number) for number in range(1, 6))

# State is reread for every request, so tests can edit threads between phases.
# A list fault applies to the second page. A delete fault applies to thread/delete.
SERVER = r"""
import json, os, sys, time
from pathlib import Path

ROOT = Path(__file__).parent
STATE = ROOT / "state.json"

def log(**entry):
    with open(ROOT / "log.jsonl", "a") as file:
        file.write(json.dumps(entry) + "\n")

def raw(data):
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()

def send(message, step=None):
    data = json.dumps(message).encode() + b"\n"
    for start in range(0, len(data), step or len(data)):
        raw(data[start:start + (step or len(data))])

def deleted(thread):
    send({"method": "thread/deleted", "params": {"threadId": thread}})

def parent(thread):
    source = thread["source"]
    spawn = source["subAgent"].get("thread_spawn", {}) if isinstance(source, dict) else {}
    return thread["parentThreadId"] or spawn.get("parent_thread_id")

def matches(thread, params):
    if thread["archived"] != params.get("archived", False):
        return False
    if params.get("modelProviders") != [] and thread["modelProvider"] != "openai":
        return False
    kinds = params.get("sourceKinds") or ["cli", "vscode"]
    if isinstance(thread["source"], str):
        return thread["source"] in kinds
    spawned = "thread_spawn" in thread["source"]["subAgent"]
    return "subAgent" in kinds or (spawned and "subAgentThreadSpawn" in kinds)

def list_threads(number, params, state):
    start = int(params.get("cursor") or 0)
    size = min(params["limit"], state.get("page_size", 100))
    found = [item for item in state["threads"] if matches(item, params)]
    end = start + size
    page = {"data": found[start:end], "nextCursor": str(end) if end < len(found) else None}
    reply = {"id": number, "result": page}
    fault = state.get("list_fault") if start else None
    if fault == "truncated":
        raw(json.dumps(reply).encode()[:40])
        sys.exit()
    if fault == "eof":
        sys.exit()
    if fault == "hang":
        time.sleep(60)
    if fault == "wrong_id":
        reply["id"] = number + 7
    if fault == "bool_id":
        reply["id"] = True
    if fault == "not_json":
        raw(b"SECRET prompt\n")
    if fault == "error":
        reply = {"id": number, "error": {"code": -1, "message": "SECRET prompt"}}
    if fault == "question":
        send({"id": 99, "method": "item/tool/requestUserInput", "params": {}})
    if fault == "repeat_cursor":
        page["nextCursor"] = params["cursor"]
    if fault == "no_data":
        del page["data"]
    if state.get("notify"):
        send({"method": "thread/status/changed", "params": {"text": "SECRET prompt"}})
    send(reply, state.get("chunk"))

def delete(number, params, state):
    fault = state.get("delete_fault")
    tree = [params["threadId"]]
    for item in tree:
        tree += [thread["id"] for thread in state["threads"] if parent(thread) == item]
    keep = tree if fault in ("error", "die_before") else state.get("keep", [])
    gone = [item for item in tree if item not in keep]
    state["threads"] = [item for item in state["threads"] if item["id"] not in gone]
    if fault == "list_breaks":
        state["list_fault"] = "eof"
        state["page_size"] = 1
        fault = "die"
    STATE.write_text(json.dumps(state))
    log(deleted=gone)
    if fault in ("die", "die_before"):
        sys.exit()
    if fault == "hang":
        time.sleep(60)
    notices = tree if fault == "lie" else [*gone, *state.get("extra_notices", [])]
    if fault not in ("reply_first", "silent"):
        for item in notices:
            deleted(item)
    if fault == "error":
        send({"id": number, "error": {"code": -1, "message": "SECRET prompt"}})
    else:
        send({"id": number, "result": {}})
    if fault == "reply_first":
        for item in notices:
            deleted(item)

names = ("HOME", "CODEX_HOME", "CODEX_SQLITE_HOME", "OPENAI_API_KEY", "DRY_WORKER_DEPTH")
log(pid=os.getpid(), argv=sys.argv[1:], cwd=os.getcwd(),
    env={name: os.environ.get(name) for name in names})
print("SECRET prompt", file=sys.stderr, flush=True)
for line in sys.stdin:
    message = json.loads(line)
    log(method=message["method"], params=message.get("params"))
    state = json.loads(STATE.read_text())
    number = message.get("id")
    if message["method"] == "initialize":
        send({"id": number, "result": {"codexHome": state.get("home", os.environ["CODEX_HOME"])}})
    elif message["method"] == "thread/list":
        list_threads(number, message["params"], state)
    elif message["method"] == "thread/delete":
        delete(number, message["params"], state)
"""


def thread(identity, days, parent=None, **fields):
    """Build a native thread. Like Codex 0.178, the edge is only in source."""
    spawn = {"parent_thread_id": str(parent), "depth": 1}
    return {
        "id": str(identity),
        "parentThreadId": None,
        "sessionId": str(E),
        "forkedFromId": None,
        "source": {"subAgent": {"thread_spawn": spawn}} if parent else "exec",
        "archived": False,
        "modelProvider": "openai",
        "updatedAt": NOW - days * 86_400,
        "status": {"type": "notLoaded"},
        "ephemeral": False,
        "preview": SECRET,
        "name": SECRET,
    } | fields


def native_threads(age_of_c=1):
    """Return the four threads of the native experiment in VALIDATION.md."""
    return [
        thread(A, 40),
        thread(D, 34),
        thread(B, 38, A),
        thread(C, age_of_c, B, archived=True),
    ]


class FakeServer:
    def __init__(self, directory: Path, profile: Path):
        self.directory = directory
        directory.mkdir()
        script = directory / "server.py"
        script.write_text(SERVER)
        self.executable = directory / "codex"
        command = shlex.join([sys.executable, str(script)])
        self.executable.write_text(f'#!/bin/sh\nexec {command} "$@"\n')
        self.executable.chmod(0o700)
        self.profile = profile
        self.state = {"threads": []}

    def set(self, *threads, **options):
        """Replace the threads when given, and merge the other options."""
        if threads:
            options["threads"] = list(threads)
        self.state = self.read() | options
        (self.directory / "state.json").write_text(json.dumps(self.state))

    def read(self):
        path = self.directory / "state.json"
        return json.loads(path.read_text()) if path.exists() else self.state

    @property
    def remaining(self):
        return {UUID(item["id"]) for item in self.read()["threads"]}

    @property
    def log(self):
        path = self.directory / "log.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()]

    @property
    def starts(self):
        return [entry for entry in self.log if "pid" in entry]

    def calls(self, method):
        return [item["params"] for item in self.log if item.get("method") == method]

    def handle(self):
        info = self.profile.stat()
        key = ProfileKey("codex", info.st_dev, info.st_ino)
        return ProfileHandle(self.profile, -1, key)

    def cleaner(self, **options):
        return CodexCleaner(str(self.executable), **options)

    async def scan(self, **options):
        return await self.cleaner(**options).scan(self.handle(), WINDOW)

    def assert_stopped(self):
        for start in self.starts:
            with pytest.raises(ProcessLookupError):
                os.kill(start["pid"], 0)
            assert not Path(start["cwd"]).exists()


@pytest.fixture
def server(tmp_path, account_profiles, monkeypatch):
    monkeypatch.setattr(codex_cleanup, "SYSTEM_CONFIG", tmp_path / "system.toml")
    fake = FakeServer(tmp_path / "server", account_profiles / "codex")
    fake.set()
    yield fake
    fake.assert_stopped()


def roots(plan):
    return {group.root: group.members for group in plan.groups}


@pytest.mark.asyncio
async def test_server_uses_only_the_worker_profile(server, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", "/outside")
    monkeypatch.setenv("CODEX_SQLITE_HOME", "/outside")
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    (server.profile / "log").mkdir()
    (server.profile / "config.toml").write_text(
        f"log_dir = {json.dumps(str(server.profile / 'log'))}\n"
        f"sqlite_home = {json.dumps(str(server.profile))}\n"
    )
    await server.scan()
    (start,) = server.starts
    assert start["argv"] == ["app-server"]
    assert start["env"] == {
        "HOME": str(server.profile.parent.parent),
        "CODEX_HOME": str(server.profile),
        "CODEX_SQLITE_HOME": None,
        "OPENAI_API_KEY": None,
        "DRY_WORKER_DEPTH": "1",
    }
    assert Path(start["cwd"]) != Path.cwd()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "config",
    [
        'sqlite_home = "/outside"',
        'log_dir = "/outside"',
        'sqlite_home = "relative"',
        'log_dir = "~/log"',
        "sqlite_home = 1",
        'sqlite_home = "PROFILE/../other"',
        'sqlite_home = "PROFILE/link/nested"',
        '[profiles.other]\nlog_dir = "/outside"',
        'experimental_thread_store = "remote"',
        "not toml",
    ],
)
@pytest.mark.parametrize("system", [False, True])
async def test_external_storage_settings_block_the_start(
    server, tmp_path, config, system
):
    (server.profile / "link").symlink_to(tmp_path)
    path = codex_cleanup.SYSTEM_CONFIG if system else server.profile / "config.toml"
    path.write_text(config.replace("PROFILE", str(server.profile)))
    with pytest.raises(CleanupError) as caught:
        await server.scan()
    assert caught.value.reason is Reason.ISOLATION_UNVERIFIED
    assert server.starts == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name",
    [
        "config.toml",
        "sessions",
        "archived_sessions",
        "log",
        "state_5.sqlite",
        "sessions/2026/12",
        "sessions/rollout.jsonl",
        "sqlite/state_5.sqlite",
    ],
)
async def test_linked_storage_blocks_the_start(server, tmp_path, name):
    link = server.profile / name
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(tmp_path / "missing")
    with pytest.raises(CleanupError) as caught:
        await server.scan()
    assert caught.value.reason is Reason.ISOLATION_UNVERIFIED
    assert server.starts == []


@pytest.mark.asyncio
async def test_replaced_profile_and_foreign_home_are_rejected(server, tmp_path):
    handle = server.handle()
    server.profile.rename(tmp_path / "old")
    server.profile.mkdir(mode=0o700)
    with pytest.raises(CleanupError) as caught:
        await server.cleaner().scan(handle, WINDOW)
    assert caught.value.reason is Reason.PROFILE_CHANGED
    assert server.starts == []

    server.set(home="/outside")
    with pytest.raises(CleanupError) as caught:
        await server.scan()
    assert caught.value.reason is Reason.ISOLATION_UNVERIFIED
    assert server.calls("thread/list") == []


@pytest.mark.asyncio
@pytest.mark.parametrize("executable", ["codex", "/missing/codex"])
async def test_unusable_executable_is_reported(server, executable):
    with pytest.raises(CleanupError) as caught:
        await CodexCleaner(executable).scan(server.handle(), WINDOW)
    assert caught.value.reason is Reason.BACKEND_UNAVAILABLE


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kinds", [("exec", "subAgent"), ("exec", "subAgentThreadSpawn")]
)
async def test_recent_archived_grandchild_keeps_the_whole_tree(
    server, monkeypatch, kinds
):
    monkeypatch.setattr(cleanup_protocol, "SOURCE_KINDS", kinds)
    server.set(*native_threads(), page_size=1)
    plan = await server.scan()
    assert roots(plan) == {D: {D}}
    assert plan.notices == (Notice("codex", Reason.RECENT, 1, incomplete=False),)
    calls = server.calls("thread/list")
    assert [(item["archived"], item["cursor"]) for item in calls] == [
        (False, None),
        (False, "1"),
        (False, "2"),
        (True, None),
    ]
    assert all(
        item["modelProviders"] == [] and item["sourceKinds"] == list(kinds)
        for item in calls
    )
    assert server.calls("thread/delete") == []


@pytest.mark.asyncio
async def test_expired_tree_is_one_candidate_without_native_text(server):
    server.set(*native_threads(35), page_size=1)
    plan = await server.scan()
    assert roots(plan) == {A: {A, B, C}, D: {D}}
    group = next(group for group in plan.groups if group.root == A)
    assert group.latest_ns == interval_end_ns(NOW - 35 * 86_400)
    assert group.estimated_bytes is None
    assert [item.id for item in group.evidence.records] == [A, B, C]
    assert (plan.profile, plan.window) == (server.handle().key, WINDOW)
    assert "SECRET" not in repr((plan, [item.evidence for item in plan.groups]))


@pytest.mark.asyncio
async def test_cutoff_uses_the_end_of_the_second(server):
    edge = WINDOW.cutoff_ns // NS_PER_SECOND
    assert WINDOW.cutoff_ns == NOW * NS_PER_SECOND - 30 * NS_PER_DAY
    server.set(thread(A, 0, updatedAt=edge - 1), thread(B, 0, updatedAt=edge))
    assert roots(await server.scan()) == {A: {A}}


@pytest.mark.asyncio
async def test_other_providers_are_listed_and_forks_are_not_children(server):
    server.set(
        thread(A, 40, modelProvider="other"),
        thread(B, 1, forkedFromId=str(A), sessionId=str(A)),
    )
    assert roots(await server.scan()) == {A: {A}}


@pytest.mark.asyncio
async def test_large_chunked_pages_and_notifications(server):
    big = "x" * 300_000
    server.set(
        thread(A, 40, preview=big),
        thread(D, 40, preview=big),
        page_size=1,
        notify=True,
        chunk=50_000,
    )
    assert roots(await server.scan()) == {A: {A}, D: {D}}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fault", "reason"),
    [
        ("truncated", Reason.SCAN_INCOMPLETE),
        ("eof", Reason.SCAN_INCOMPLETE),
        ("repeat_cursor", Reason.SCAN_INCOMPLETE),
        ("wrong_id", Reason.UNRECOGNIZED),
        ("bool_id", Reason.UNRECOGNIZED),
        ("not_json", Reason.UNRECOGNIZED),
        ("question", Reason.UNRECOGNIZED),
        ("no_data", Reason.UNRECOGNIZED),
        ("error", Reason.SCAN_FAILED),
    ],
)
async def test_missing_page_never_yields_a_plan(server, fault, reason):
    server.set(thread(A, 40), thread(D, 40), page_size=1, list_fault=fault)
    with pytest.raises(CleanupError) as caught:
        await server.scan()
    assert caught.value.reason is reason
    assert "SECRET" not in str(caught.value)


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", ["operation_timeout", "request_timeout"])
async def test_timeout_reaps_the_server(server, limit):
    server.set(thread(A, 40), thread(D, 40), page_size=1, list_fault="hang")
    with pytest.raises(CleanupError) as caught:
        await server.scan(**{limit: 1.5})
    assert caught.value.reason is Reason.TIMEOUT


@pytest.mark.asyncio
async def test_oversized_frame_is_rejected(server, monkeypatch):
    monkeypatch.setattr(cleanup_protocol, "MAX_FRAME_BYTES", 100_000)
    server.set(thread(A, 40, preview="x" * 300_000))
    with pytest.raises(CleanupError) as caught:
        await server.scan()
    assert caught.value.reason is Reason.UNRECOGNIZED


async def wait_for_calls(server, method, count=1):
    async with asyncio.timeout(10):
        while len(server.calls(method)) < count:
            await asyncio.sleep(0.02)


@pytest.mark.asyncio
async def test_cancelled_scan_reaps_the_server(server):
    server.set(thread(A, 40), thread(D, 40), page_size=1, list_fault="hang")
    task = asyncio.create_task(server.scan())
    await wait_for_calls(server, "thread/list", 2)
    task.cancel()
    with pytest.raises((asyncio.CancelledError, CleanupError)):
        await task
    assert task.cancelling() == 1
    server.assert_stopped()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"status": {"type": "active", "activeFlags": []}}, Reason.ACTIVE),
        ({"status": {"type": "systemError"}}, Reason.UNRECOGNIZED),
        ({"status": {"type": SECRET}}, Reason.UNRECOGNIZED),
        ({"status": None}, Reason.UNRECOGNIZED),
        ({"ephemeral": True}, Reason.UNRECOGNIZED),
        ({"updatedAt": None}, Reason.TIME_UNKNOWN),
        ({"updatedAt": 1.5}, Reason.TIME_UNKNOWN),
        ({"updatedAt": True}, Reason.TIME_UNKNOWN),
    ],
)
async def test_uncertain_member_keeps_only_its_tree(server, fields, reason):
    server.set(thread(A, 40), thread(B, 40, A, **fields), thread(D, 40))
    plan = await server.scan()
    assert roots(plan) == {D: {D}}
    assert plan.notices == (Notice("codex", reason, 1),)
    assert "SECRET" not in repr(plan)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("child", "reason"),
    [
        (thread(B, 40, A, parentThreadId=str(D)), Reason.CONFLICT),
        (thread(B, 40, E), Reason.SCAN_INCOMPLETE),
        (thread(B, 40, source={"subAgent": "review"}), Reason.CONFLICT),
        (thread(B, 40, parentThreadId=str(A)), Reason.CONFLICT),
        (thread(A, 39), Reason.CHANGED),
        (thread(A, 40, archived=True), Reason.CHANGED),
        (thread("not-a-uuid", 40), Reason.UNRECOGNIZED),
    ],
)
async def test_unclear_relations_reject_the_listing(server, child, reason):
    server.set(thread(A, 40), thread(D, 40), child)
    with pytest.raises(CleanupError) as caught:
        await server.scan()
    assert caught.value.reason is reason


@pytest.mark.asyncio
async def test_matching_parents_and_repeated_records_are_accepted(server):
    child = thread(B, 40, A, parentThreadId=str(A))
    server.set(thread(A, 40), child, child)
    assert roots(await server.scan()) == {A: {A, B}}


def record(identity, parent=None):
    source = "subAgent" if parent else "exec"
    return ThreadRecord(identity, parent, source, False, 1, "idle", False)


def test_groups_include_every_generation():
    records = [record(C, B), record(B, A), record(D), record(A)]
    assert build_groups(records) == {
        A: (record(A), record(B, A), record(C, B)),
        D: (record(D),),
    }


@pytest.mark.parametrize(
    ("records", "reason"),
    [
        ([record(A), record(B, C), record(C, B)], Reason.CONFLICT),
        ([record(A), record(B, B)], Reason.CONFLICT),
        # The same child under two roots
        ([record(A), record(D), record(B, A), record(B, D)], Reason.CHANGED),
    ],
)
def test_cycles_and_overlaps_are_rejected(records, reason):
    with pytest.raises(CleanupError) as caught:
        build_groups(records)
    assert caught.value.reason is reason
