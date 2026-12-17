"""Show a cleanup preview, ask for one confirmation, and report the outcome.

Everything printed here comes from counts, IDs and fixed text. Paths, titles and
native output never reach this module.
"""

import asyncio
import os
import select
import signal
import sys
import termios
from collections import Counter
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

from rich import box
from rich.console import Console
from rich.table import Table
from rich.text import Text

from drydock_agents.core.cleanup import (
    BackendPreview,
    BackendReport,
    CleanupReport,
    Notice,
    Outcome,
    PreviewSummary,
    Reason,
    SizeTotal,
    Status,
)
from drydock_agents.interfaces.worker_display import WORKER_COLORS, worker_display_name

# Neither kind of size is a measurement of the disk space that becomes free.
_SIZE_SOURCES = {"claude": "logical file size"}
_REMOVED_ITEMS = {"claude": "file"}


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" + ("" if number == 1 else "s")


def _bytes(size: int) -> str:
    value = float(size)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024:
            break
        value /= 1024
    else:
        unit = "TiB"
    return f"{size} B" if unit == "B" else f"{value:.1f} {unit}"


def _size(total: SizeTotal, backend: str) -> str:
    if total.known_bytes is None:
        return "size unknown"
    source = _SIZE_SOURCES.get(backend, "native-reported")
    text = f"{_bytes(total.known_bytes)} ({source})"
    if total.unknown_groups:
        unknown = _count(total.unknown_groups, "conversation")
        return f"known part {text}, size unknown for {unknown}"
    return text


def _utc(ns: int) -> str:
    moment = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(microseconds=ns // 1000)
    return f"{moment:%Y-%m-%d %H:%M:%S} UTC"


def _harness(backend: str) -> Text:
    return Text(worker_display_name(backend), style=WORKER_COLORS.get(backend, ""))


def _preview_row(item: BackendPreview) -> tuple[str, str, str, str]:
    if not item.scanned:
        return "not scanned", "—", "—", "—"
    recent = next(
        (n.groups for n in item.notices if n.reason == Reason.RECENT),
        0 if item.complete else "—",
    )
    kept = "Uncounted" if recent is None else str(recent)
    if not item.groups:
        return "0", kept, "—", "—"
    total = item.estimated
    if total.known_bytes is None:
        return str(item.groups), kept, "Unknown", "—"
    size = _bytes(total.known_bytes)
    if total.unknown_groups:
        size += "+"
    return (
        str(item.groups),
        kept,
        size,
        _SIZE_SOURCES.get(item.backend, "native-reported"),
    )


def _preview_table(backends: tuple[BackendPreview, ...]) -> Table:
    table = Table(box=box.SIMPLE, padding=(0, 1), pad_edge=False, header_style="bold")
    table.add_column("Harness")
    table.add_column("To delete", justify="right", style="bold")
    table.add_column("Kept (recent)", justify="right")
    table.add_column("Est. size", justify="right")
    table.add_column("Source", style="dim")
    for item in backends:
        table.add_row(_harness(item.backend), *_preview_row(item))
    return table


@contextmanager
def _interruptible() -> Generator[int]:
    """Let Ctrl+C end a blocking wait on the terminal.

    While an event loop runs, Ctrl+C only marks the task as cancelled, and the
    wait would go on. The yielded descriptor becomes readable on Ctrl+C, so that
    a signal arriving just before the wait is not missed either.
    """
    wakeup, writer = os.pipe()
    os.set_blocking(writer, False)
    previous_fd = signal.set_wakeup_fd(writer, warn_on_full_buffer=False)
    previous = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        task = asyncio.current_task()
        if task is not None and task.cancelling():
            raise KeyboardInterrupt  # Ctrl+C arrived before the handler changed.
        yield wakeup
    finally:
        signal.signal(signal.SIGINT, previous)
        signal.set_wakeup_fd(previous_fd)
        os.close(wakeup)
        os.close(writer)


class CleanupDisplay:
    """The terminal side of one cleanup run. Prompts and alerts go to stderr."""

    def __init__(self, out: Console, err: Console):
        self._out = out
        self._err = err
        self._groups = 0
        self._approved = False

    def _alert(self, text: str, end: str = "\n") -> None:
        self._err.print(text, end=end, soft_wrap=True)

    def show_preview(self, summary: PreviewSummary) -> None:
        self._groups = summary.groups
        self._write_preview(summary)
        # Redirecting stdout must not hide the scope of a destructive prompt.
        if (
            summary.groups
            and not summary.dry_run
            and not sys.stdout.isatty()
            and sys.stdin.isatty()
            and sys.stderr.isatty()
        ):
            CleanupDisplay(self._err, self._err)._write_preview(summary)

    def _write_preview(self, summary: PreviewSummary) -> None:
        out = self._out
        days = _count(summary.window.days, "day")
        title = Text("Cleanup preview", style="bold")
        if summary.dry_run:
            title.append("  DRY RUN", style="cyan")
        out.print(title)
        out.print(
            f"Last active before {_utc(summary.window.cutoff_ns)} ({days} ago)",
            soft_wrap=False,
        )
        table = _preview_table(summary.backends)
        # Measure before Rich can truncate a count or a harness name.
        if (
            out.measure(table, options=out.options.update(width=200)).maximum
            <= out.width
        ):
            out.print(table, soft_wrap=False)
        else:
            out.print()
            for item in summary.backends:
                count, recent, size, source = _preview_row(item)
                out.print(_harness(item.backend))
                if not item.scanned:
                    out.print("  not scanned")
                    continue
                out.print(f"  To delete {count}   Recent {recent}", soft_wrap=False)
                if item.groups:
                    detail = f" ({source})" if source != "—" else ""
                    out.print(f"  Est. size {size}{detail}", soft_wrap=False)
            out.print()

        if summary.groups:
            totals = [b.estimated for b in summary.backends if b.groups]
            known = [t.known_bytes for t in totals if t.known_bytes is not None]
            unknown = sum(t.unknown_groups for t in totals)
            out.print(
                f"{_count(summary.groups, 'conversation')} to delete", style="bold"
            )
            if known:
                label = "Known size" if unknown else "Estimated size"
                detail = (
                    f" · size unknown for {_count(unknown, 'conversation')}"
                    if unknown
                    else ""
                )
                out.print(f"{label}  {_bytes(sum(known))}{detail}", soft_wrap=False)
        elif all(b.complete for b in summary.backends):
            out.print("No matching conversations.")

        for item in summary.backends:
            for notice in item.notices:
                if notice.reason == Reason.RECENT and not notice.incomplete:
                    continue
                self._notice(notice, preview=True)

        if not summary.groups:
            return
        out.print()
        out.print("Before deleting", style="bold yellow")
        out.print("• Deleted conversations cannot be resumed.", soft_wrap=False)
        if any(item.backend == "claude" and item.groups for item in summary.backends):
            out.print(
                "• Claude Code removes local MCP task data, including unfinished tasks.\n"
                "  Remote tasks are not cancelled.",
                soft_wrap=False,
            )
        out.print(
            "• Do not run the native CLIs on these profiles during cleanup.",
            soft_wrap=False,
        )
        out.print()

    def _notice(self, notice: Notice, *, preview: bool = False) -> None:
        line = Text()
        if preview:
            line.append_text(_harness(notice.backend))
        line.append("  ")
        if notice.incomplete:
            line.append("warning: ", style="yellow")
        if notice.reason == Reason.SHARED_DATA_KEPT and notice.backend == "claude":
            line.append("Shared file history is kept.")
        else:
            line.append(notice.message)
        if notice.groups is not None:
            line.append(f" ({_count(notice.groups, 'conversation')})")
        self._out.print(line, soft_wrap=False)

    def confirm(self) -> bool:
        if not sys.stdin.isatty() or not sys.stderr.isatty():
            raise EOFError
        question = (
            f"Permanently delete {_count(self._groups, 'conversation')}? "
            "They cannot be resumed. [y/N]: "
        )
        with _interruptible() as wakeup:
            # Keys typed before the preview was visible are not an answer to it.
            termios.tcflush(sys.stdin, termios.TCIFLUSH)
            try:
                while True:
                    self._alert(question, end="")
                    # The terminal is readable once a whole line was entered.
                    select.select([sys.stdin, wakeup], [], [])
                    line = sys.stdin.buffer.readline()
                    if not line.endswith(b"\n"):
                        raise EOFError
                    answer = line.decode(errors="replace").strip().lower()
                    if answer in ("", "n", "no"):
                        return False
                    if answer in ("y", "yes"):
                        self._approved = True
                        return True
                    self._alert("Enter y or n.")
            except EOFError, KeyboardInterrupt:
                self._alert("")
                raise

    def show_result(self, report: CleanupReport) -> None:
        interrupted = report.status is Status.INTERRUPTED
        if report.status is Status.EXECUTED or (interrupted and self._approved):
            if interrupted:
                self._alert("Cleanup was interrupted. No further deletions will start.")
            self._out.print("Cleanup results", style="bold")
            for item in report.backends:
                self._show_report(item)
            if report.exit_code:
                self._alert(
                    "Cleanup is not complete. Run a new preview to see what remains."
                )
            return
        if interrupted:
            self._alert("Interrupted. Nothing was deleted.")
            return
        if report.status is Status.UNCONFIRMED:
            self._alert(
                "Nothing was deleted. Confirmation must be typed in an interactive "
                "terminal. Add --dry-run to preview without confirmation."
            )
        elif report.status is Status.DECLINED:
            self._out.print("Declined. Nothing was deleted.")
        elif report.status is Status.PREVIEWED:
            self._out.print("Dry run. Nothing was deleted.", style="bold cyan")
        else:
            self._out.print("There is nothing to delete.")
        if not all(item.preview.complete for item in report.backends):
            self._alert(
                "Some conversations could not be checked. See the warnings in the preview."
            )

    def _show_report(self, item: BackendReport) -> None:
        name = _harness(item.backend)
        if not item.preview.scanned:
            self._out.print(Text.assemble(name, ": not scanned"))
            for notice in item.preview.notices:
                self._notice(notice)
            return
        outcomes = ", ".join(
            f"{item.count(outcome)} {outcome.value}" for outcome in Outcome
        )
        self._out.print(
            Text.assemble(
                name,
                f": {_count(item.preview.groups, 'candidate')}, {outcomes}, "
                f"{item.unprocessed_groups} not processed",
            )
        )
        if removed := sum(result.removed_items or 0 for result in item.results):
            noun = _REMOVED_ITEMS.get(item.backend, "conversation record")
            self._out.print(f"  removed: {_count(removed, noun)}")
        released = item.released
        if item.count(Outcome.DELETED) or released.known_bytes != 0:
            self._out.print(f"  removed data: {_size(released, item.backend)}")
        skipped = Counter(
            result.reason
            for result in item.results
            if result.outcome is Outcome.SKIPPED and result.reason is not None
        )
        for reason, count in skipped.items():
            self._out.print(f"  skipped ({count}): {reason.text}")
        for result in item.results:
            if (
                result.outcome not in (Outcome.FAILED, Outcome.UNKNOWN)
                or result.reason is None
            ):
                continue
            progress = ""
            if result.removed_items is not None and result.remaining_items is not None:
                progress = (
                    f" Items removed: {result.removed_items}, "
                    f"remaining: {result.remaining_items}."
                )
            self._out.print(
                f"  {result.outcome.value} {result.root}: {result.reason.text}{progress}"
            )
        for notice in item.notices:
            self._notice(notice)
        if not item.preview.complete:
            self._out.print(
                "  warning: the scan was incomplete, see the preview above."
            )
