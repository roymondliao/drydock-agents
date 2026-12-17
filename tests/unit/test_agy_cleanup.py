"""agy cleanup against a fake native command. No real profile or agy is used."""

import asyncio
import os
import sys
from contextlib import aclosing
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from uuid import UUID

import pytest

from drydock_agents.adapters.agy import cleanup
from drydock_agents.adapters.agy.cleanup import (
    AgyCleaner,
    parse_deleted,
    parse_list,
    parse_preview,
)
from drydock_agents.core.adapter import Output
from drydock_agents.core.cleanup import (
    NS_PER_DAY,
    NS_PER_SECOND,
    CleanupError,
    GroupResult,
    Outcome,
    ProfileHandle,
    ProfileKey,
    Reason,
    parse_window,
)

STARTED = int(datetime(2026, 12, 17, 9, 30, tzinfo=UTC).timestamp()) * NS_PER_SECOND
WINDOW = parse_window("30d", STARTED)  # cutoff 2026-11-17 09:30 UTC
OLD = "2026-11-07 12:34"
NEW = "2026-12-16 12:34"
A, B, C, D, E = (
    UUID(f"{digit * 8}-{digit * 4}-4{digit * 3}-8{digit * 3}-{digit * 12}")
    for digit in "abcde"
)
DRY = "\nDry run only; no changes made.\n"
SECRET = "SECRET title"


@dataclass(frozen=True)
class Talk:
    id: UUID
    parent: UUID | None = None
    modified: str = OLD
    status: str = "idle"
    title: str = SECRET
    kb: float = 40


class FakeAgy:
    """Render native tables from a small store and record every command."""

    def __init__(self, *talks):
        self.talks = {talk.id: talk for talk in talks}
        self.commands = []
        self.calls = []
        self.rules = None  # roots chosen by the age filter; default is all old trees
        self.hooks = []  # (argv prefix, callable) run once, before the reply
        self.on_delete = None

    def update(self, identity, **changes):
        self.talks[identity] = replace(self.talks[identity], **changes)

    def before(self, *prefix, nth=1, do):
        self.hooks.append([prefix, nth, do])

    def count(self, *prefix):
        return sum(call[: len(prefix)] == prefix for call in self.calls)

    def tree(self, root, depth=0):
        rows = [(self.talks[root], depth)]
        for talk in self.talks.values():
            if talk.parent == root:
                rows += self.tree(talk.id, depth + 1)
        return rows

    def roots(self):
        return [talk.id for talk in self.talks.values() if talk.parent is None]

    def selected(self):
        if self.rules is not None:
            return [root for root in self.rules if root in self.talks]
        return [
            root
            for root in self.roots()
            if all(talk.modified < "2026-11-18" for talk, _ in self.tree(root))
        ]

    def preview(self, roots):
        if not roots:
            return "No conversations matched.\n"
        groups = [self.tree(root) for root in roots]
        rows = [row for group in groups for row in group]
        total = sum(talk.kb for talk, _ in rows)
        subs = len(rows) - len(roots)
        tally = (
            f"{len(roots)} main conversation(s) and {subs} subagent(s)"
            if subs
            else f"{len(rows)} conversation(s)"
        )
        lines = [
            f"Matched {tally} to delete ({total:.1f} KB on disk):",
            f"{'ID':<48}{'SIZE':<10}{'MODIFIED':<12}{'ROLE':<10}TITLE",
        ]
        for talk, depth in rows:
            name = "   " * (depth - 1) + "└─ " * bool(depth) + str(talk.id)
            role = "subagent" if depth else "main"
            lines.append(
                f"{name:<48}{talk.kb:.1f} KB   {talk.modified[:10]:<12}{role:<10}"
                f"{talk.title}"
            )
        return "\n".join(lines) + "\n" + DRY

    def listing(self):
        if not self.talks:
            return "No saved conversations.\n"
        total = sum(talk.kb for talk in self.talks.values())
        lines = [
            f"Saved conversations: {len(self.talks)} (total {total:.1f} KB)",
            f"{'ID':<38}{'SIZE':<10}{'MODIFIED':<18}{'STATUS':<8}TITLE",
        ]
        lines += [
            f"{talk.id!s:<38}{talk.kb:.1f} KB   {talk.modified:<18}{talk.status:<8}"
            f"{talk.title}"
            for talk in self.talks.values()
        ]
        return "\n".join(lines) + "\n"

    def delete(self, root):
        rows = self.tree(root)
        for talk, _ in rows:
            del self.talks[talk.id]
        size = sum(talk.kb for talk, _ in rows)
        return f"Deleted {len(rows)} conversation(s), reclaimed {size:.1f} KB.\n"

    async def __call__(self, command):
        assert command.cwd.is_dir()
        self.commands.append(command)
        call = command.argv[2:]
        self.calls.append(call)
        for hook in list(self.hooks):
            if call[: len(hook[0])] == hook[0]:
                hook[1] -= 1
                if hook[1] == 0:
                    self.hooks.remove(hook)
                    reply = hook[2]()
                    if asyncio.iscoroutine(reply):
                        reply = await reply
                    if isinstance(reply, Output):
                        return reply
        match call:
            case ("clean", "--older-than", "30d", "--dry-run"):
                return out(self.preview(self.selected()))
            case ("list", "--limit", "0"):
                return out(self.listing())
            case ("clean", "--dry-run", root):
                return out(self.preview([UUID(root)]))
            case ("clean", "--yes", root):
                if self.on_delete is not None:
                    return self.on_delete(UUID(root))
                return out(self.delete(UUID(root)))
        raise AssertionError(f"Unexpected native command: {call}")


def out(text, returncode=0):
    return Output(text.encode(), b"SECRET stderr", returncode)


@pytest.fixture
def profile(account_profiles):
    path = account_profiles / "agy"
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    info = os.fstat(fd)
    yield ProfileHandle(path, fd, ProfileKey("agy", info.st_dev, info.st_ino))
    os.close(fd)


@pytest.fixture
def install(monkeypatch):
    def build(*talks):
        agy = FakeAgy(*talks)
        monkeypatch.setattr(cleanup, "run_process", agy)
        return agy

    return build


def family(**last):
    """A > B > C nested three deep, and an unrelated D."""
    return Talk(A), Talk(B, A), Talk(C, B, **last), Talk(D)


async def scan(profile):
    return await AgyCleaner(sys.executable).scan(profile, WINDOW)


async def run(profile, plan):
    async with aclosing(AgyCleaner(sys.executable).execute(profile, plan)) as results:
        return [result async for result in results]


def facts(notices):
    return [(notice.reason, notice.groups, notice.incomplete) for notice in notices]


def failure(call, *args):
    with pytest.raises(CleanupError) as caught:
        call(*args)
    return caught.value.reason


# Parsing


def test_nested_trees_are_rebuilt_without_counting_twice():
    text = FakeAgy(*family(), Talk(E, D)).preview([A, D])
    trees = parse_preview(text.encode())
    assert {
        root: {row.id: row.parent for row in tree.rows} for root, tree in trees.items()
    } == {A: {A: None, B: A, C: B}, D: {D: None, E: D}}
    assert [tree.estimated_bytes for tree in trees.values()] == [120 * 1024, 80 * 1024]


def test_main_row_that_shows_the_tree_size_is_used_alone():
    text = FakeAgy(*family()).preview([A, D])
    text = text.replace(f"{A!s:<48}40.0 KB", f"{A!s:<48}120.0 KB", 1)
    assert "120.0 KB" in text
    trees = parse_preview(text.encode())
    assert trees[A].estimated_bytes == 120 * 1024
    assert trees[D].estimated_bytes == 40 * 1024


def test_size_that_does_not_add_up_is_unknown():
    text = FakeAgy(Talk(A)).preview([A]).replace("(40.0 KB on", "(95.0 KB on")
    assert parse_preview(text.encode())[A].estimated_bytes is None


def test_siblings_with_continued_branches():
    rows = [
        (f"{A}", "main"),
        (f"├── {B}", "subagent"),
        (f"│   └── {C}", "subagent"),
        (f"└── {D}", "subagent"),
    ]
    text = (
        "Matched 1 main conversation(s) and 3 subagent(s) to delete (4.0 MB on disk):\n"
        "ID  SIZE  MODIFIED  ROLE  TITLE\n"
        + "".join(f"{name}  1.0 MB  2026-11-07  {role}  x\n" for name, role in rows)
        + DRY
    )
    tree = parse_preview(text.encode())[A]
    assert {row.id: row.parent for row in tree.rows} == {A: None, B: A, C: B, D: A}
    assert tree.estimated_bytes == 4 * 1024**2


@pytest.mark.parametrize(
    "title",
    [
        "",
        f"{E} 9.0 GB 2020-01-01 subagent",
        "└─ busy main (120.0 KB with subagents)",
        "\x1b[31mred\x07   \x85 \x0b \r tail",
    ],
)
def test_titles_never_supply_fields(title):
    agy = FakeAgy(Talk(A, title=title))
    (row,) = parse_preview(agy.preview([A]).encode())[A].rows
    listed = parse_list(agy.listing().encode())
    assert (row.id, row.label, row.modified) == (A, "main", "2026-11-07")
    assert (listed.keys(), listed[A].label) == ({A}, "idle")


@pytest.mark.parametrize(
    "text",
    [
        "No conversations matched.\n",
        "No saved conversations.\n",
        "No conversations found older than 30d.\n" + DRY,
        "No conversation(s) to delete.",
    ],
)
def test_plain_absence_is_empty(text):
    assert parse_preview(text.encode()) == {}


@pytest.mark.parametrize("parse", [parse_preview, parse_list])
@pytest.mark.parametrize(
    "text",
    [
        "",
        "\n\n",
        DRY,
        "Something else\n",
        "No conversations could be read.\n",
        "No conversations in this workspace.\n",
        "No conversations found.\nwarning: 2 skipped\n",
        '{"conversations": []}\n',
    ],
)
def test_unclear_output_is_never_empty(parse, text):
    assert failure(parse, text.encode()) is Reason.UNRECOGNIZED


def change(old, new):
    return lambda text: text.replace(old, new, 1)


def drop(identity):
    return lambda text: "\n".join(
        line for line in text.split("\n") if str(identity) not in line
    )


@pytest.mark.parametrize(
    ("edit", "reason"),
    [
        (drop(D), Reason.SCAN_INCOMPLETE),
        (drop(C), Reason.SCAN_INCOMPLETE),
        (drop(B), Reason.SCAN_INCOMPLETE),
        (drop(A), Reason.UNRECOGNIZED),
        (change("Dry run only; no changes made.", ""), Reason.SCAN_INCOMPLETE),
        (change("2 main", "3 main"), Reason.SCAN_INCOMPLETE),
        (change(str(D), str(D)[:13]), Reason.UNRECOGNIZED),
        (change(str(D), str(D)[:-1] + "…"), Reason.UNRECOGNIZED),
        (change(str(D), str(A)), Reason.CONFLICT),
        (change("subagent  ", "main      "), Reason.UNRECOGNIZED),
        (change("main      ", "other     "), Reason.UNRECOGNIZED),
        (change("main      ", "          "), Reason.UNRECOGNIZED),
        (change("ROLE", "KIND"), Reason.UNRECOGNIZED),
        (change("2026-11-07", "5 weeks ago"), Reason.UNRECOGNIZED),
        (change("Matched", "Found"), Reason.UNRECOGNIZED),
        (change(DRY, f"\nand 3 more{DRY}"), Reason.UNRECOGNIZED),
    ],
)
def test_incomplete_preview_is_rejected(edit, reason):
    text = edit(FakeAgy(*family()).preview([A, D]))
    assert failure(parse_preview, text.encode()) is reason


def test_skipped_tree_level_is_rejected():
    agy = FakeAgy(Talk(D), Talk(E, D), *family()[:3])
    text = drop(B)(agy.preview([D, A])).replace("3 subagent", "2 subagent")
    assert failure(parse_preview, text.encode()) is Reason.UNRECOGNIZED


@pytest.mark.parametrize(
    ("edit", "reason"),
    [
        (drop(B), Reason.SCAN_INCOMPLETE),
        (change("conversations: 4", "conversations: 5"), Reason.SCAN_INCOMPLETE),
        (change(str(B), str(B)[:8]), Reason.UNRECOGNIZED),
        (change(str(B), str(A)), Reason.CONFLICT),
        (change(OLD, OLD[:10]), Reason.UNRECOGNIZED),
        (change("idle    ", "        "), Reason.UNRECOGNIZED),
        (change("STATUS", "STATE"), Reason.UNRECOGNIZED),
    ],
)
def test_incomplete_list_is_rejected(edit, reason):
    text = edit(FakeAgy(*family()).listing())
    assert failure(parse_list, text.encode()) is reason


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Deleted 3 conversation(s), reclaimed 120.0 KB.\n", (3, 120 * 1024)),
        (
            "Deleted 1 main conversation(s) and 2 subagent(s), reclaimed 1.5 MB.",
            (3, 3 * 512 * 1024),
        ),
        ("Deleted 1 conversation, reclaimed 512 B.", (1, 512)),
        ("", None),
        ("Deleted some conversations.", None),
        ("Deleted 1 conversation(s), reclaimed 1 B.\n" * 2, None),
    ],
)
def test_deletion_report(text, expected):
    assert parse_deleted(text.encode()) == expected


# Scanning


@pytest.mark.asyncio
async def test_scan_commands_and_isolation(profile, install, monkeypatch):
    for name in ("XDG_CONFIG_HOME", "GEMINI_CLI_HOME", "GEMINI_API_KEY"):
        monkeypatch.setenv(name, "/ambient")
    monkeypatch.setenv("TZ", "Asia/Taipei")
    agy = install(*family())
    plan = await scan(profile)
    assert [command.argv for command in agy.commands] == [
        (sys.executable, "conversations", "clean", "--older-than", "30d", "--dry-run"),
        (sys.executable, "conversations", "list", "--limit", "0"),
    ]
    for command in agy.commands:
        assert command.env_overrides["HOME"] == str(profile.path)
        assert command.env_overrides["TZ"] == "UTC"
        assert command.env_overrides["NO_COLOR"] == "1"
        assert {
            "XDG_CONFIG_HOME",
            "GEMINI_CLI_HOME",
            "GEMINI_API_KEY",
        } <= command.env_remove
        assert not command.cwd.exists()
    assert len({command.cwd for command in agy.commands}) == 2

    assert (plan.profile, plan.window, plan.notices) == (profile.key, WINDOW, ())
    assert [(group.root, group.members) for group in plan.groups] == [
        (A, {A, B, C}),
        (D, {D}),
    ]
    assert [group.estimated_bytes for group in plan.groups] == [120 * 1024, 40 * 1024]
    end = int(datetime(2026, 11, 7, 12, 35, tzinfo=UTC).timestamp()) * NS_PER_SECOND
    assert plan.groups[0].latest_ns == end - 1
    assert SECRET not in repr(plan) + repr(plan.groups[0].evidence)


@pytest.mark.asyncio
async def test_empty_profile(profile, install):
    install()
    plan = await scan(profile)
    assert (plan.groups, plan.notices) == ((), ())


@pytest.mark.asyncio
async def test_minute_must_end_before_the_cutoff(profile, install):
    minute = int(datetime(2026, 11, 7, 12, 34, tzinfo=UTC).timestamp())
    agy = install(Talk(A))
    agy.rules = [A]
    boundary = (minute + 60) * NS_PER_SECOND + 30 * NS_PER_DAY
    cleaner = AgyCleaner(sys.executable)
    plan = await cleaner.scan(profile, parse_window("30d", boundary))
    assert [group.root for group in plan.groups] == [A]
    plan = await cleaner.scan(profile, parse_window("30d", boundary - 1))
    assert plan.groups == ()
    assert facts(plan.notices) == [(Reason.RECENT, 1, False)]


@pytest.mark.asyncio
async def test_recent_grandchild_keeps_the_tree(profile, install):
    agy = install(*family(modified=NEW))
    plan = await scan(profile)
    assert [group.root for group in plan.groups] == [D]
    assert facts(plan.notices) == [(Reason.RECENT, None, False)]
    agy.rules = [A, D]  # even if the native filter selected it
    plan = await scan(profile)
    assert [group.root for group in plan.groups] == [D]
    assert facts(plan.notices) == [(Reason.RECENT, 1, False)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"status": "running"}, Reason.ACTIVE),
        ({"modified": "2026-11-08 00:01"}, Reason.CONFLICT),
        ({"modified": "-"}, Reason.TIME_UNKNOWN),
        (None, Reason.CONFLICT),  # missing from the list
    ],
)
async def test_unverified_member_keeps_only_its_tree(profile, install, changes, reason):
    agy = install(*family())

    def edit():
        if changes is None:
            del agy.talks[C]
        else:
            agy.update(C, **changes)

    agy.before("list", do=edit)
    plan = await scan(profile)
    assert [group.root for group in plan.groups] == [D]
    assert facts(plan.notices) == [(reason, 1, True)]


@pytest.mark.asyncio
async def test_expired_rows_missing_from_the_preview_are_reported(profile, install):
    install(*family()).rules = [D]
    plan = await scan(profile)
    assert [group.root for group in plan.groups] == [D]
    assert facts(plan.notices) == [(Reason.SCAN_INCOMPLETE, None, True)]


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["clean", "list"])
@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        (lambda: out("", 1), Reason.SCAN_FAILED),
        (lambda: out(""), Reason.UNRECOGNIZED),
    ],
)
async def test_failed_query_is_not_an_empty_scan(
    profile, install, command, reply, reason
):
    install(*family()).before(command, do=reply)
    with pytest.raises(CleanupError) as caught:
        await scan(profile)
    assert caught.value.reason is reason


@pytest.mark.asyncio
@pytest.mark.parametrize("level", [1, 2, 3, 4])
async def test_linked_storage_is_refused_before_any_command(
    profile, install, tmp_path, level
):
    agy = install(*family())
    outside = tmp_path / "outside"
    outside.mkdir()
    names = (".gemini", "antigravity-cli", "conversations", f"{A}.db")[:level]
    link = profile.path.joinpath(*names)
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(outside)
    with pytest.raises(CleanupError) as caught:
        await scan(profile)
    assert caught.value.reason is Reason.ISOLATION_UNVERIFIED
    assert agy.calls == []


@pytest.mark.asyncio
async def test_regular_storage_is_accepted(profile, install):
    install(Talk(A))
    storage = profile.path / ".gemini" / "antigravity-cli" / "conversations"
    storage.mkdir(parents=True)
    (storage / f"{A}.db").touch()
    assert [group.root for group in (await scan(profile)).groups] == [A]


# Execution


@pytest.mark.asyncio
async def test_each_tree_is_deleted_once_by_its_root(profile, install):
    agy = install(*family())
    plan = await scan(profile)
    agy.calls.clear()
    assert await run(profile, plan) == [
        GroupResult(A, Outcome.DELETED, None, 3, 0, 120 * 1024),
        GroupResult(D, Outcome.DELETED, None, 1, 0, 40 * 1024),
    ]
    rules = ("clean", "--older-than", "30d", "--dry-run")
    listing = ("list", "--limit", "0")
    assert agy.calls == [
        call
        for root in (A, D)
        for call in (
            rules,
            listing,
            ("clean", "--dry-run", str(root)),
            ("clean", "--yes", str(root)),
            listing,
        )
    ]


@pytest.mark.asyncio
async def test_new_candidates_do_not_widen_the_plan(profile, install):
    agy = install(Talk(A), Talk(E, modified=NEW))
    plan = await scan(profile)
    agy.update(E, modified=OLD)
    agy.talks[D] = Talk(D)
    assert [result.root for result in await run(profile, plan)] == [A]
    assert agy.talks.keys() == {D, E}
    assert agy.count("clean", "--yes") == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("edit", "reason"),
    [
        (lambda agy: agy.update(C, modified=NEW), Reason.CHANGED),
        (lambda agy: agy.update(C, modified="2026-11-07 12:35"), Reason.CHANGED),
        (lambda agy: agy.update(C, status="running"), Reason.ACTIVE),
        (lambda agy: agy.update(C, parent=A), Reason.CHANGED),
        (lambda agy: agy.update(C, kb=48), Reason.CHANGED),
        (lambda agy: agy.talks.update({E: Talk(E, C)}), Reason.CHANGED),
        (lambda agy: agy.talks.pop(C), Reason.CHANGED),
        (lambda agy: agy.delete(A), Reason.MISSING),
    ],
)
async def test_changed_tree_is_skipped(profile, install, edit, reason):
    agy = install(*family())
    plan = await scan(profile)
    edit(agy)
    first, second = await run(profile, plan)
    assert first == GroupResult(A, Outcome.SKIPPED, reason)
    assert (second.root, second.outcome) == (D, Outcome.DELETED)
    assert agy.count("clean", "--yes", str(A)) == 0


@pytest.mark.asyncio
async def test_retitling_is_not_a_change(profile, install):
    agy = install(Talk(A))
    plan = await scan(profile)
    agy.update(A, title="renamed")
    (result,) = await run(profile, plan)
    assert result.outcome is Outcome.DELETED


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("edit", "reason"),
    [
        (lambda agy: agy.talks.update({E: Talk(E, C)}), Reason.CHANGED),
        (lambda agy: agy.update(C, modified=NEW), Reason.CHANGED),
        (lambda agy: out(agy.preview([A, D])), Reason.CHANGED),
        (lambda agy: out("No conversations found."), Reason.CHANGED),
        (lambda agy: out("", 1), Reason.SCAN_FAILED),
        (lambda agy: out("unexpected"), Reason.UNRECOGNIZED),
    ],
)
async def test_id_preview_must_match_the_approved_tree(profile, install, edit, reason):
    agy = install(*family())
    plan = await scan(profile)

    def apply():
        reply = edit(agy)
        return reply if isinstance(reply, Output) else None

    agy.before("clean", "--dry-run", do=apply)
    first, second = await run(profile, plan)
    assert first == GroupResult(A, Outcome.SKIPPED, reason)
    assert second.outcome is Outcome.DELETED
    assert agy.count("clean", "--yes", str(A)) == 0


@pytest.mark.asyncio
async def test_failed_survey_stops_before_deletion(profile, install):
    agy = install(*family())
    plan = await scan(profile)
    agy.before("list", do=lambda: out("garbled"))
    with pytest.raises(CleanupError) as caught:
        await run(profile, plan)
    assert caught.value.reason is Reason.UNRECOGNIZED
    assert agy.count("clean", "--yes") == 0


@pytest.mark.asyncio
async def test_plan_for_another_profile_is_refused(profile, install):
    agy = install(Talk(A))
    plan = await scan(profile)
    agy.calls.clear()
    with pytest.raises(CleanupError) as caught:
        await run(profile, replace(plan, profile=ProfileKey("agy", 0, 0)))
    assert caught.value.reason is Reason.PROFILE_CHANGED
    assert agy.calls == []


def deletion(*removed, text="", returncode=0):
    def act(agy):
        for identity in removed:
            del agy.talks[identity]
        return out(text, returncode)

    return act


THREE = "Deleted 3 conversation(s), reclaimed 120.0 KB."
TWO = "Deleted 2 conversation(s), reclaimed 80.0 KB."
UNSURE = (Outcome.UNKNOWN, Reason.RESULT_UNKNOWN)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("act", "expected"),
    [
        (
            deletion(text="error", returncode=1),
            (Outcome.FAILED, Reason.DELETE_FAILED, 0, 3, None),
        ),
        (
            deletion(B, C, text=TWO, returncode=1),
            (Outcome.FAILED, Reason.PARTIALLY_DELETED, 2, 1, 80 * 1024),
        ),
        (
            deletion(B, C, returncode=1),
            (Outcome.FAILED, Reason.PARTIALLY_DELETED, 2, 1, None),
        ),
        (deletion(B, C, text=THREE), (*UNSURE, 2, 1, None)),
        (deletion(text=THREE), (*UNSURE, 0, 3, None)),
        (deletion(A, B, C, text=TWO), (*UNSURE, 3, 0, None)),
        (deletion(A, B, C, text=THREE, returncode=1), (*UNSURE, 3, 0, None)),
        (deletion(A, B, C, text="done"), (*UNSURE, 3, 0, None)),
    ],
)
async def test_report_and_list_must_agree(profile, install, act, expected):
    agy = install(*family())
    plan = await scan(profile)
    agy.on_delete = lambda root: act(agy) if root == A else out(agy.delete(root))
    results = await run(profile, plan)
    assert results[0] == GroupResult(A, *expected)
    # An unknown result stops this backend. A known failure does not.
    stopped = expected[0] is Outcome.UNKNOWN
    assert [result.root for result in results] == ([A] if stopped else [A, D])
    assert agy.count("clean", "--yes", str(A)) == 1


@pytest.mark.asyncio
async def test_unreadable_list_after_deletion_is_unknown(profile, install):
    agy = install(*family())
    plan = await scan(profile)
    agy.before("list", nth=2, do=lambda: out("", 1))
    assert await run(profile, plan) == [GroupResult(A, *UNSURE)]
    assert agy.count("clean", "--yes") == 1


async def hang():
    await asyncio.Event().wait()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("removed", "expected"),
    [
        ((), (Outcome.FAILED, Reason.TIMEOUT, 0, 3)),
        ((C,), (Outcome.FAILED, Reason.PARTIALLY_DELETED, 1, 2)),
        ((A, B, C), (Outcome.DELETED, None, 3, 0)),
    ],
)
async def test_timed_out_deletion_is_listed_and_not_resent(
    profile, install, removed, expected
):
    agy = install(*family()[:3])
    cleaner = AgyCleaner(sys.executable, timeout=0.05)
    plan = await cleaner.scan(profile, WINDOW)

    def stall():
        deletion(*removed)(agy)
        return hang()

    agy.before("clean", "--yes", do=stall)
    results = [result async for result in cleaner.execute(profile, plan)]
    assert results == [GroupResult(A, *expected)]
    assert agy.count("clean", "--yes") == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stage", "expected"),
    [
        ("delete", GroupResult(A, Outcome.FAILED, Reason.INTERRUPTED, 0, 3)),
        ("list", GroupResult(A, Outcome.UNKNOWN, Reason.INTERRUPTED)),
    ],
)
async def test_cancellation_reports_the_current_tree_only(
    profile, install, stage, expected
):
    agy = install(*family())
    plan = await scan(profile)
    reached = asyncio.Event()

    def stall():
        reached.set()
        return hang()

    if stage == "delete":
        agy.before("clean", "--yes", do=stall)
    else:
        agy.before("list", nth=2, do=stall)
    results = []

    async def collect():
        async for result in AgyCleaner(sys.executable).execute(profile, plan):
            results.append(result)

    task = asyncio.create_task(collect())
    async with asyncio.timeout(5):
        await reached.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert results == [expected]
    assert agy.count("clean", "--yes") == 1
    assert D in agy.talks


# Real child processes, still without agy


def script(tmp_path, body):
    path = tmp_path / "agy"
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(0o700)
    return str(path)


@pytest.mark.asyncio
async def test_child_environment(profile, tmp_path, monkeypatch):
    monkeypatch.setenv("TZ", "Asia/Taipei")
    monkeypatch.setenv("HOME", "/ambient")
    monkeypatch.setenv("XDG_DATA_HOME", "/ambient")
    log = tmp_path / "log"
    executable = script(
        tmp_path,
        "import os, sys\n"
        f"with open({str(log)!r}, 'a') as log:\n"
        "    print(os.environ['HOME'], os.environ['TZ'],"
        " 'XDG_DATA_HOME' in os.environ, repr(sys.stdin.read()),"
        " os.listdir(), file=log)\n"
        "print('No conversations found.')\n",
    )
    plan = await AgyCleaner(executable).scan(profile, WINDOW)
    assert plan.groups == ()
    assert log.read_text() == f"{profile.path} UTC False '' []\n" * 2


@pytest.mark.asyncio
async def test_slow_child_is_reaped(profile, tmp_path, assert_reaped):
    pid = tmp_path / "pid"
    executable = script(
        tmp_path,
        "import os, pathlib, time\n"
        f"pathlib.Path({str(pid)!r}).write_text(str(os.getpid()))\n"
        "time.sleep(60)\n",
    )
    with pytest.raises(CleanupError) as caught:
        await AgyCleaner(executable, timeout=2).scan(profile, WINDOW)
    assert caught.value.reason is Reason.TIMEOUT
    assert_reaped(int(pid.read_text()))


@pytest.mark.asyncio
async def test_missing_executable(profile, tmp_path):
    with pytest.raises(CleanupError) as caught:
        await AgyCleaner(str(tmp_path / "absent")).scan(profile, WINDOW)
    assert caught.value.reason is Reason.BACKEND_UNAVAILABLE


@pytest.mark.asyncio
async def test_replaced_executable_blocks_delete(profile, install, tmp_path):
    fake = install(Talk(A))
    cleaner = AgyCleaner(script(tmp_path, "# original"))
    plan = await cleaner.scan(profile, WINDOW)
    assert plan.groups
    script(tmp_path, "# replacement")
    with pytest.raises(CleanupError) as error:
        await anext(cleaner.execute(profile, plan))
    assert error.value.reason is Reason.BACKEND_UNAVAILABLE
    assert fake.count("clean", "--yes") == 0
