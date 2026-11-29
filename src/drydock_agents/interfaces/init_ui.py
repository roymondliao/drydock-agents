from collections.abc import Callable, Iterable

import typer
from prompt_toolkit.application import Application
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.key_binding.key_processor import KeyPressEvent
from prompt_toolkit.layout import HSplit, Layout
from prompt_toolkit.styles import Style
from prompt_toolkit.widgets import CheckboxList, Label, RadioList
from rich.text import Text


_WORKER_LABELS = {
    "codex": ("Codex", "cyan"),
    "claude": ("Claude Code", "magenta"),
    "agy": ("Agy", "green"),
}


def worker_summary(prefix: str, names: Iterable[str]) -> Text:
    summary = Text(prefix)
    summary.append_text(
        Text(", ").join(
            Text(name, style=_WORKER_LABELS.get(name, (name, ""))[1]) for name in names
        )
        or Text("(none)")
    )
    return summary


def choose_action() -> str:
    actions = ("Done", "Set up workers", "Disable workers")
    menu = RadioList(
        [(action, action) for action in actions],
        default="Done",
        select_on_focus=True,
        open_character="[",
        select_character="x",
        close_character="]",
    )
    return _ask("Worker setup", menu, lambda: menu.current_value)


def choose_workers(
    prompt: str, choices: list[tuple[str, str | None]], *, show_versions: bool
) -> list[str]:
    labels = []
    for backend, version in choices:
        name, color = _WORKER_LABELS.get(backend, (backend, ""))
        label = FormattedText([(f"fg:ansi{color}" if color else "", name)])
        if show_versions:
            label.extend(
                [("", " "), ("fg:ansiyellow", f"({version or 'version unknown'})")]
            )
        labels.append((backend, label))
    menu = CheckboxList(labels, select_character="x")
    return _ask(prompt, menu, lambda: menu.current_values, toggle=" · Space to toggle")


def _ask[T](
    prompt: str,
    menu: CheckboxList[str] | RadioList[str],
    result: Callable[[], T],
    *,
    toggle: str = "",
) -> T:
    keys = KeyBindings()

    @keys.add("enter", eager=True)
    def confirm(event: KeyPressEvent) -> None:
        event.app.exit(result=result())

    @keys.add("c-c", eager=True)
    def cancel(event: KeyPressEvent) -> None:
        event.app.exit(exception=typer.Abort())

    layout = Layout(
        HSplit(
            [
                Label(prompt),
                Label(f"↑/↓ to move{toggle} · Enter to confirm · Ctrl+C to cancel"),
                menu,
            ]
        ),
        focused_element=menu,
    )
    style = Style.from_dict(
        {"checkbox-selected": "underline", "radio-selected": "underline"}
    )
    return Application[T](layout=layout, key_bindings=keys, style=style).run()
