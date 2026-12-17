"""Terminal presentation of a cleanup plan, without access to any profile."""

from io import StringIO
from uuid import UUID

from rich.console import Console
from rich.text import Text

from drydock_agents.core.cleanup import (
    BackendPreview,
    BackendReport,
    CleanupReport,
    GroupResult,
    Notice,
    Outcome,
    PreviewSummary,
    Reason,
    SizeTotal,
    Status,
    Window,
)
from drydock_agents.interfaces.cleanup_display import CleanupDisplay

WINDOW = Window(7, 1797519483000000000, 1796914683000000000)
SAMPLE = PreviewSummary(
    WINDOW,
    True,
    (
        BackendPreview("codex", True, 29, SizeTotal(None, 29), ()),
        BackendPreview(
            "agy",
            True,
            7,
            SizeTotal(20342374, 0),
            (Notice("agy", Reason.RECENT, None, False),),
        ),
        BackendPreview(
            "claude",
            True,
            6,
            SizeTotal(613478, 0),
            (
                Notice("claude", Reason.RECENT, 17, False),
                Notice("claude", Reason.SHARED_DATA_KEPT, None, False),
            ),
        ),
    ),
)


def render(width=80, *, terminal=False, no_color=False):
    stream = StringIO()
    console = Console(
        file=stream,
        width=width,
        force_terminal=terminal,
        color_system="standard" if terminal else None,
        no_color=no_color,
        highlight=False,
        markup=False,
        soft_wrap=True,
    )
    display = CleanupDisplay(console, console)
    display.show_preview(SAMPLE)
    return stream, display


def test_sample_counts_only_known_sizes_and_distinguishes_unknown_counts():
    stream, _ = render()
    output = stream.getvalue()
    assert "\x1b" not in output
    text = " ".join(output.split())
    assert "Cleanup preview DRY RUN" in text
    assert "2026-12-10 14:58:03 UTC" in text
    assert "Codex 29 0 Unknown" in text
    assert "Antigravity CLI 7 Uncounted 19.4 MiB native-reported" in text
    assert "Claude Code 6 17 599.1 KiB logical file size" in text
    assert "42 conversations to delete" in text
    assert "Known size 20.0 MiB · size unknown for 29 conversations" in text
    assert "Active at or after" not in text


def test_worker_colors_in_preview_and_results(monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    stream, display = render(terminal=True)
    items = tuple(
        BackendReport(
            item,
            tuple(
                GroupResult(UUID(int=i), Outcome.DELETED) for i in range(item.groups)
            ),
            (),
        )
        for item in SAMPLE.backends
    )
    display.show_result(CleanupReport(WINDOW, Status.EXECUTED, items))
    preview, results = stream.getvalue().split("Cleanup results")
    for block in (preview, results):
        for code, name in [(36, "Codex"), (32, "Antigravity CLI"), (35, "Claude Code")]:
            assert f"\x1b[{code}m{name}" in block


def test_narrow_terminal_without_color_keeps_full_names_and_sizes():
    stream, _ = render(40, terminal=True, no_color=True)
    output = stream.getvalue()
    assert all(f"\x1b[{code}m" not in output for code in (36, 32, 35))
    text = Text.from_ansi(output).plain
    assert "…" not in text
    assert "Antigravity CLI" in text and "Recent Uncounted" in text
    assert "599.1 KiB" in text and "42 conversations to delete" in text
    assert max(map(len, text.splitlines())) <= 40
