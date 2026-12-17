"""Claude conversation cleanup on synthetic profiles under tmp_path."""

import asyncio
import errno
import os
from contextlib import asynccontextmanager
from uuid import UUID

import pytest

from drydock_agents.adapters.claude.cleanup import ClaudeCleaner
from drydock_agents.core.cleanup import (
    NS_PER_DAY,
    NS_PER_SECOND,
    CleanupError,
    Outcome,
    ProfileHandle,
    ProfileKey,
    Reason,
    Status,
    parse_window,
    run_cleanup,
)

STARTED = 1_797_500_000 * NS_PER_SECOND + 123
WINDOW = parse_window("30d", STARTED)
OLD = STARTED - 40 * NS_PER_DAY
RECENT = STARTED - 2 * NS_PER_DAY
A, B, C, D = (UUID(int=number) for number in range(1, 5))
SUBAGENT = "subagents/agent-1.jsonl"
NESTED = "subagents/workflows/run/agent-2.jsonl"
TOOL = "tool-results/output.txt"
MCP = "mcp-tasks/task.json"
RELATED = (SUBAGENT, NESTED, TOOL, MCP)


class Profile:
    def __init__(self, root, outside):
        self.root = root
        self.outside = outside
        self.projects = root / "projects"

    def write(self, path, content="data", mtime=OLD):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        os.utime(path, ns=(mtime, mtime))
        return path

    def main(self, root=A, *, project="-repo", mtime=OLD):
        return self.write(self.projects / project / f"{root}.jsonl", mtime=mtime)

    def session(self, root=A, *, project="-repo"):
        return self.projects / project / str(root)

    def add(self, root=A, *related, mtime=OLD):
        for name in related:
            self.write(self.session(root) / name, mtime=mtime)

    def files(self):
        return {
            str(path.relative_to(self.root))
            for path in self.root.rglob("*")
            if not path.is_dir()
        }


@pytest.fixture
def profile(tmp_path):
    root = tmp_path / "claude"
    root.mkdir(mode=0o700)
    outside = tmp_path / "outside"
    outside.mkdir()
    return Profile(root, outside)


@pytest.fixture
def handle(profile):
    fd = os.open(profile.root, os.O_RDONLY | os.O_DIRECTORY)
    info = os.fstat(fd)
    yield ProfileHandle(
        profile.root, fd, ProfileKey("claude", info.st_dev, info.st_ino)
    )
    os.close(fd)


@pytest.fixture
def scan(handle):
    return lambda: asyncio.run(ClaudeCleaner().scan(handle, WINDOW))


@pytest.fixture
def execute(handle):
    async def collect(plan):
        return [result async for result in ClaudeCleaner().execute(handle, plan)]

    return lambda plan: asyncio.run(collect(plan))


def roots(plan):
    return [group.root for group in plan.groups]


def kept(plan):
    """Return counts by reason, without the fixed shared-data notice."""
    return {
        notice.reason: notice.groups
        for notice in plan.notices
        if notice.reason is not Reason.SHARED_DATA_KEPT
    }


def record_removals(monkeypatch, *, before=lambda number: None):
    """Record every removal. The callback sees the number of the next one."""
    names = []
    for function in ("unlink", "rmdir"):
        original = getattr(os, function)

        def remove(name, *, dir_fd, original=original):
            before(len(names) + 1)
            original(name, dir_fd=dir_fd)
            names.append(name)

        monkeypatch.setattr(os, function, remove)
    return names


def fail_second(number):
    if number == 2:
        raise OSError(errno.EIO, "SECRET /private/path")


def test_mixed_project_removes_only_expired_conversations(profile, scan, execute):
    profile.main(A)
    profile.add(A, *RELATED)
    profile.main(B, mtime=RECENT)
    profile.main(C, mtime=WINDOW.cutoff_ns)
    profile.main(D, mtime=WINDOW.cutoff_ns - 1)
    profile.write(profile.projects / "-repo/memory/MEMORY.md")
    profile.write(profile.root / "settings.json")
    profile.write(profile.root / "history.jsonl")
    before = profile.files()

    plan = scan()

    assert roots(plan) == [A, D]
    assert kept(plan) == {Reason.RECENT: 2}
    assert not any(notice.incomplete for notice in plan.notices)
    assert [group.estimated_bytes for group in plan.groups] == [20, 4]
    assert plan.groups[0].members == {A}
    assert profile.files() == before

    first, second = execute(plan)

    assert (first.root, first.outcome) == (A, Outcome.DELETED)
    assert (first.removed_items, first.remaining_items) == (5, 0)
    assert first.reported_bytes == 20
    assert (second.root, second.outcome) == (D, Outcome.DELETED)
    assert not profile.session(A).exists()
    assert profile.files() == {
        f"projects/-repo/{B}.jsonl",
        f"projects/-repo/{C}.jsonl",
        "projects/-repo/memory/MEMORY.md",
        "settings.json",
        "history.jsonl",
    }


@pytest.mark.parametrize("name", RELATED)
@pytest.mark.parametrize("mtime", [RECENT, WINDOW.cutoff_ns])
def test_newer_related_file_keeps_the_whole_group(profile, scan, name, mtime):
    profile.main()
    profile.add(A, *RELATED)
    profile.add(A, name, mtime=mtime)

    plan = scan()

    assert roots(plan) == []
    assert kept(plan) == {Reason.RECENT: 1}


@pytest.mark.parametrize("name", RELATED)
def test_latest_related_time_is_reported(profile, scan, name):
    profile.main()
    profile.add(A, name, mtime=OLD + 5)
    assert scan().groups[0].latest_ns == OLD + 5


def test_duplicate_conversation_is_skipped_even_when_one_copy_is_recent(profile, scan):
    profile.main(A, project="-one")
    profile.main(A, project="-two", mtime=RECENT)
    profile.main(B)

    plan = scan()

    assert roots(plan) == [B]
    assert kept(plan) == {Reason.CONFLICT: 1}


def test_orphans_backups_and_unknown_names_are_not_conversations(profile, scan):
    profile.add(A, *RELATED)
    project = profile.projects / "-repo"
    for name in (
        f"{B}.jsonl.bak",
        f"{B.hex}.jsonl",
        f"agent-{B}.jsonl",
        f"{B}.jsonl\n",
        "notes.jsonl",
    ):
        profile.write(project / name)
    profile.write(project / "nested" / f"{C}.jsonl")
    profile.write(profile.projects / ".DS_Store")

    plan = scan()

    assert (plan.groups, plan.notices) == ((), ())


@pytest.mark.parametrize("create", [True, False])
def test_profile_without_conversations_is_empty(profile, scan, create):
    if create:
        profile.projects.mkdir()
    assert (scan().groups, scan().notices) == ((), ())


def test_unfinished_mcp_task_is_removed_by_age_without_reading_it(
    profile, scan, execute
):
    profile.main()
    task = profile.write(profile.session() / MCP, '{"status": "working"}')
    task.chmod(0)

    assert [item.outcome for item in execute(scan())] == [Outcome.DELETED]
    assert profile.files() == set()


def test_only_known_paths_are_opened_or_listed(profile, scan, execute, monkeypatch):
    profile.main()
    profile.add(A, *RELATED, "other/data.txt")
    profile.write(profile.root / "file-history" / str(A) / "snapshot")
    opened, listed = [], []
    real_open, real_listdir = os.open, os.listdir

    def spy_open(path, flags, *args, **kwargs):
        opened.append(path)
        return real_open(path, flags, *args, **kwargs)

    def spy_listdir(fd):
        listed.append(os.fstat(fd).st_ino)
        return real_listdir(fd)

    session_inode = profile.session().stat().st_ino
    with monkeypatch.context() as patch:
        patch.setattr(os, "open", spy_open)
        patch.setattr(os, "listdir", spy_listdir)
        results = execute(scan())

    assert [item.outcome for item in results] == [Outcome.DELETED]
    # Directories only. No conversation file is ever opened.
    assert set(opened) == {
        "projects",
        "-repo",
        str(A),
        "subagents",
        "workflows",
        "run",
        "tool-results",
        "mcp-tasks",
    }
    assert session_inode not in listed
    assert profile.files() == {
        f"projects/-repo/{A}/other/data.txt",
        f"file-history/{A}/snapshot",
    }


def test_unknown_directories_do_not_change_the_plan(profile, scan, execute):
    profile.main(A)
    profile.add(A, SUBAGENT)
    profile.main(B)
    plan = scan()

    profile.add(A, "other/data.txt", mtime=RECENT)
    # B had no session directory at all when the plan was made.
    profile.add(B, "other/data.txt", mtime=RECENT)
    hidden = profile.session(A) / "other"
    hidden.chmod(0)
    try:
        rescan = scan()
        assert roots(rescan) == roots(plan) == [A, B]
        assert rescan.notices == plan.notices
        for again, group in zip(rescan.groups, plan.groups, strict=True):
            assert again.latest_ns == group.latest_ns
            assert again.estimated_bytes == group.estimated_bytes
        results = execute(plan)
    finally:
        hidden.chmod(0o700)

    assert [item.outcome for item in results] == [Outcome.DELETED] * 2
    assert profile.files() == {
        f"projects/-repo/{root}/other/data.txt" for root in (A, B)
    }


def test_shared_snapshots_are_kept_and_left_out_of_the_estimate(profile, scan, execute):
    profile.main()
    history = profile.root / "file-history"
    snapshot = profile.write(history / str(A) / "snapshot", "x" * 1000, mtime=RECENT)
    (history / str(B)).mkdir()
    os.link(snapshot, history / str(B) / "snapshot")

    plan = scan()

    assert plan.groups[0].estimated_bytes == 4
    (notice,) = plan.notices
    assert (notice.reason, notice.incomplete) == (Reason.SHARED_DATA_KEPT, False)
    execute(plan)
    assert profile.files() == {f"file-history/{root}/snapshot" for root in (A, B)}


@pytest.mark.parametrize(
    "name", [f"{A}.jsonl", str(A), f"{A}/subagents", f"{A}/{TOOL}"]
)
def test_links_in_a_group_are_not_followed(profile, scan, name):
    profile.main(B)
    if not name.endswith(".jsonl"):
        profile.main(A)
    target = profile.outside / "target"
    if name.endswith((".jsonl", ".txt")):
        profile.write(target)
    else:
        profile.write(target / "agent.jsonl")
    link = profile.projects / "-repo" / name
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target)

    plan = scan()

    assert roots(plan) == [B]
    assert kept(plan) == {Reason.UNRECOGNIZED: 1}


def test_special_file_makes_the_group_unrecognized(profile, scan):
    profile.main()
    profile.add(A, TOOL)
    os.mkfifo(profile.session() / "tool-results/pipe")
    assert kept(scan()) == {Reason.UNRECOGNIZED: 1}


def test_unreadable_related_directory_skips_only_its_group(profile, scan):
    profile.main(A)
    profile.add(A, SUBAGENT)
    profile.main(B)
    directory = profile.session(A) / "subagents"
    directory.chmod(0)
    try:
        plan = scan()
    finally:
        directory.chmod(0o700)
    assert roots(plan) == [B]
    assert kept(plan) == {Reason.PERMISSION_DENIED: 1}
    assert any(notice.incomplete for notice in plan.notices)


def test_unlistable_project_stops_the_backend(profile, scan):
    profile.main(A, project="-one")
    profile.main(B, project="-two")
    (profile.projects / "-two").chmod(0)
    try:
        with pytest.raises(CleanupError) as caught:
            scan()
    finally:
        (profile.projects / "-two").chmod(0o700)
    assert caught.value.reason is Reason.PERMISSION_DENIED


@pytest.mark.parametrize("linked", ["projects", "projects/-linked"])
def test_linked_project_storage_stops_the_backend(profile, scan, linked):
    profile.write(profile.outside / f"{A}.jsonl")
    link = profile.root / linked
    link.parent.mkdir(exist_ok=True)
    link.symlink_to(profile.outside)
    with pytest.raises(CleanupError) as caught:
        scan()
    assert caught.value.reason is Reason.UNRECOGNIZED


def replace_file(path):
    """Keep size and mtime so that only the inode differs."""
    info = path.stat()
    copy = path.with_name("copy")
    copy.write_bytes(path.read_bytes())
    os.utime(copy, ns=(info.st_mtime_ns, info.st_mtime_ns))
    copy.rename(path)


def replace_session(profile):
    moved = profile.session().rename(profile.outside / "moved")
    profile.session().mkdir()
    for child in list(moved.iterdir()):
        child.rename(profile.session() / child.name)


def link_tool(profile):
    path = profile.session() / TOOL
    path.unlink()
    path.symlink_to(profile.write(profile.outside / "kept.txt"))


CHANGES = {
    "main resumed": (lambda p: p.main(mtime=RECENT), Reason.CHANGED),
    "main replaced": (lambda p: replace_file(p.main()), Reason.CHANGED),
    "related replaced": (lambda p: replace_file(p.session() / TOOL), Reason.CHANGED),
    "resized": (
        lambda p: p.write(p.session() / TOOL, "longer content"),
        Reason.CHANGED,
    ),
    "member added": (lambda p: p.add(A, "subagents/new.jsonl"), Reason.CHANGED),
    "empty directory added": (
        lambda p: (p.session() / "subagents/empty").mkdir(),
        Reason.CHANGED,
    ),
    "member removed": (lambda p: (p.session() / TOOL).unlink(), Reason.CHANGED),
    "session replaced": (replace_session, Reason.CHANGED),
    "linked": (link_tool, Reason.UNRECOGNIZED),
    "main removed": (
        lambda p: (p.projects / "-repo" / f"{A}.jsonl").unlink(),
        Reason.MISSING,
    ),
    "duplicated": (lambda p: p.main(project="-other"), Reason.CONFLICT),
    "project replaced": (
        lambda p: (
            (p.projects / "-repo").rename(p.projects / "-moved"),
            p.main(project="-third", root=C),
        ),
        Reason.CHANGED,
    ),
}


@pytest.mark.parametrize("change", CHANGES)
def test_change_after_preview_skips_the_group(
    profile, scan, execute, monkeypatch, change
):
    profile.main()
    profile.add(A, *RELATED)
    plan = scan()
    apply, reason = CHANGES[change]
    apply(profile)
    before = profile.files()
    removed = record_removals(monkeypatch)

    (result,) = execute(plan)

    assert (result.outcome, result.reason) == (Outcome.SKIPPED, reason)
    assert removed == []
    assert profile.files() == before
    assert all(path.exists() for path in profile.outside.iterdir())


def test_new_known_data_in_a_new_session_directory_is_a_change(profile, scan, execute):
    profile.main()
    plan = scan()
    profile.add(A, SUBAGENT)
    (result,) = execute(plan)
    assert (result.outcome, result.reason) == (Outcome.SKIPPED, Reason.CHANGED)


def test_new_candidates_are_not_added_to_an_approved_plan(profile, scan, execute):
    profile.main(A)
    plan = scan()
    other = profile.main(B)
    assert [item.root for item in execute(plan)] == [A]
    assert other.exists()


def test_plan_from_another_profile_is_rejected(profile, handle, scan):
    profile.main()
    plan = scan()
    other = ProfileHandle(handle.path, handle.fd, ProfileKey("claude", 0, 0))

    async def run():
        async for _ in ClaudeCleaner().execute(other, plan):
            pass

    with pytest.raises(CleanupError) as caught:
        asyncio.run(run())
    assert caught.value.reason is Reason.PROFILE_CHANGED
    assert profile.files()


def test_removal_order_is_files_then_directories_then_main(
    profile, scan, execute, monkeypatch
):
    profile.main()
    profile.add(A, NESTED, SUBAGENT, TOOL)
    plan = scan()
    removed = record_removals(monkeypatch)

    execute(plan)

    assert removed == [
        "agent-2.jsonl",
        "agent-1.jsonl",
        "output.txt",
        "run",
        "workflows",
        "subagents",
        "tool-results",
        str(A),
        f"{A}.jsonl",
    ]


def test_second_failure_keeps_the_main_file_and_a_rerun_finishes(
    profile, scan, execute, monkeypatch
):
    main = profile.main(A)
    profile.add(A, *RELATED)
    profile.main(B)
    plan = scan()
    with monkeypatch.context() as patch:
        record_removals(patch, before=fail_second)
        first, second = execute(plan)

    assert (first.outcome, first.reason) == (Outcome.FAILED, Reason.PARTIALLY_DELETED)
    assert (first.removed_items, first.remaining_items) == (1, 4)
    assert first.reported_bytes == 4
    assert main.exists()
    # The failure belongs to one group. The next group is still attempted.
    assert (second.root, second.outcome) == (B, Outcome.FAILED)
    assert (second.reason, second.removed_items) == (Reason.DELETE_FAILED, 0)

    assert [item.outcome for item in execute(scan())] == [Outcome.DELETED] * 2
    assert profile.files() == set()


def test_file_added_during_removal_stops_before_the_main_file(
    profile, scan, execute, monkeypatch
):
    main = profile.main()
    profile.add(A, SUBAGENT)
    plan = scan()

    def add_file(number):
        if number == 2:
            profile.add(A, "subagents/new.jsonl", mtime=RECENT)

    with monkeypatch.context() as patch:
        record_removals(patch, before=add_file)
        (result,) = execute(plan)

    assert (result.outcome, result.reason) == (
        Outcome.FAILED,
        Reason.PARTIALLY_DELETED,
    )
    assert (result.removed_items, result.remaining_items) == (1, 1)
    assert main.exists()
    assert (profile.session() / "subagents/new.jsonl").exists()


def test_directory_swapped_for_a_link_during_removal_is_not_followed(
    profile, scan, execute, monkeypatch
):
    profile.main()
    profile.add(A, "tool-results/a.txt", "tool-results/b.txt")
    plan = scan()
    tools = profile.session() / "tool-results"
    moved = profile.outside / "moved"

    def swap(number):
        if number == 1:
            # The first file still goes through the verified descriptor.
            tools.rename(moved)
            tools.symlink_to(moved)

    with monkeypatch.context() as patch:
        record_removals(patch, before=swap)
        (result,) = execute(plan)

    assert (result.outcome, result.removed_items) == (Outcome.FAILED, 1)
    assert [path.name for path in moved.iterdir()] == ["b.txt"]


def test_cancellation_reports_progress_and_starts_no_other_group(
    profile, handle, monkeypatch
):
    """Run through the coordinator, which owns the cancellation contract."""
    main = profile.main(A)
    profile.add(A, *RELATED)
    other = profile.main(B)

    class Profiles:
        @asynccontextmanager
        async def open(self, backend):
            yield handle

        @asynccontextmanager
        async def exclusive(self, key):
            yield handle

    class UI:
        def show_preview(self, summary):
            assert summary.groups == 2

        def confirm(self):
            return True

        def show_result(self, report):
            raise AssertionError("The caller displays the report")

    def run():
        return run_cleanup(
            WINDOW,
            ("claude",),
            cleaners={"claude": ClaudeCleaner},
            profiles=Profiles(),
            ui=UI(),
            dry_run=False,
        )

    async def cancelled():
        task = asyncio.current_task()
        assert task is not None
        with monkeypatch.context() as patch:
            removed = record_removals(
                patch, before=lambda number: number == 2 and task.cancel()
            )
            report = await run()
            await asyncio.sleep(0.01)
            return report, removed

    report, removed = asyncio.run(cancelled())

    assert (report.status, report.exit_code) == (Status.INTERRUPTED, 130)
    (result,) = report.backends[0].results
    assert (result.root, result.outcome) == (A, Outcome.FAILED)
    assert result.reason is Reason.INTERRUPTED
    assert (result.removed_items, result.remaining_items) == (2, 3)
    assert report.backends[0].unprocessed_groups == 1
    assert len(removed) == 2
    assert main.exists() and other.exists()

    report = asyncio.run(run())

    assert (report.status, report.exit_code) == (Status.EXECUTED, 0)
    assert profile.files() == set()


def test_file_descriptors_are_closed(profile, scan, execute, monkeypatch):
    profile.main(A)
    profile.add(A, *RELATED)
    profile.main(B)
    profile.add(B, TOOL)
    (profile.session(B) / "tool-results/link").symlink_to(profile.outside)

    def next_fd():
        fd = os.dup(0)
        os.close(fd)
        return fd

    before = next_fd()
    plan = scan()
    with monkeypatch.context() as patch:
        record_removals(patch, before=fail_second)
        execute(plan)
    execute(scan())
    assert next_fd() == before


def test_shared_transcript_is_not_counted_as_exclusive(profile, scan):
    path = profile.main()
    os.link(path, profile.outside / "shared")
    assert not scan().groups


def test_new_sibling_during_cleanup_preserves_main(profile, scan, execute, monkeypatch):
    main = profile.main()
    profile.add(A, TOOL)
    plan = scan()
    record_removals(
        monkeypatch, before=lambda n: profile.add(A, MCP) if n == 1 else None
    )
    (result,) = execute(plan)
    assert result.outcome == Outcome.FAILED
    assert main.exists() and (profile.session() / MCP).exists()
