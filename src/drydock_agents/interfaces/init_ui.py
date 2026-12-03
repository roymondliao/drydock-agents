from collections.abc import Callable, Iterable
from importlib.resources import files
import tomllib

import typer
from prompt_toolkit.application import Application
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.key_binding.key_processor import KeyPressEvent
from prompt_toolkit.layout import HSplit, Layout
from prompt_toolkit.styles import Style
from prompt_toolkit.widgets import CheckboxList, Label, RadioList
from rich.text import Text

from drydock_agents.core.settings import BackendDefaults, DefaultEdits
from drydock_agents.interfaces.worker_display import worker_display_name


_WORKER_COLORS = {"codex": "cyan", "claude": "magenta", "agy": "green"}


def worker_summary(prefix: str, names: Iterable[str]) -> Text:
    summary = Text(prefix)
    summary.append_text(
        Text(", ").join(
            Text(name, style=_WORKER_COLORS.get(name, "")) for name in names
        )
        or Text("(none)")
    )
    return summary


def choose_action() -> str:
    actions = ("Done", "Set up workers", "Disable workers")
    return _choose("Worker setup", [(action, action) for action in actions])


def _choose(prompt: str | FormattedText, choices: list[tuple[str, str]]) -> str:
    menu = RadioList(
        choices,
        default=choices[0][0],
        select_on_focus=True,
        open_character="[",
        select_character="x",
        close_character="]",
    )
    return _ask(prompt, menu, lambda: menu.current_value)


def _worker_fragment(backend: str) -> tuple[str, str]:
    name = "Agy" if backend == "agy" else worker_display_name(backend)
    color = _WORKER_COLORS.get(backend, "")
    return (f"fg:ansi{color}" if color else "", name)


def choose_workers(
    prompt: str, choices: list[tuple[str, str | None]], *, show_versions: bool
) -> list[str]:
    labels = []
    for backend, version in choices:
        label = FormattedText([_worker_fragment(backend)])
        if show_versions:
            label.extend(
                [("", " "), ("fg:ansiyellow", f"({version or 'version unknown'})")]
            )
        labels.append((backend, label))
    menu = CheckboxList(labels, select_character="x")
    return _ask(prompt, menu, lambda: menu.current_values, toggle=" · Space to toggle")


def edit_defaults(
    current: dict[str, BackendDefaults],
) -> dict[str, DefaultEdits]:
    if (
        _choose(
            "Edit model and effort preferences",
            [("skip", "Skip preferences"), ("edit", "Choose model and effort")],
        )
        == "skip"
    ):
        return {}
    snapshot = tomllib.loads(
        files("drydock_agents.adapters")
        .joinpath("models.toml")
        .read_text(encoding="utf-8")
    )["provider"]
    edits = {}
    for backend, defaults in current.items():
        provider = snapshot[backend]
        models: dict[str, list[str]] = provider["models"]
        unknown = provider.get("effort_unknown_models", [])
        model = _choose_preference(
            backend, "model", defaults.model, [*models, *unknown]
        )
        selected = defaults.model if model == "keep" else _preference_value(model)
        fields: dict[str, str | None] = {}
        if model != "keep":
            fields["model"] = selected
        levels, note = _effort_choices(models, selected)
        keep_effort = (
            selected == defaults.model
            or defaults.effort is None
            or (selected is not None and defaults.effort in levels)
        )
        effort = _choose_preference(
            backend, f"effort{note}", defaults.effort, levels, keep=keep_effort
        )
        if effort != "keep":
            fields["effort"] = _preference_value(effort)
        if fields:
            edits[backend] = DefaultEdits(
                fields, tuple(levels) if selected is not None else ()
            )
    return edits


def _effort_choices(
    models: dict[str, list[str]], selected: str | None
) -> tuple[list[str], str]:
    if selected is None:
        union = list(
            dict.fromkeys(level for levels in models.values() for level in levels)
        )
        return union, " (available levels depend on the native model)"
    levels = models.get(selected)
    if levels is None:
        return [], " (effort support unknown)"
    if not levels:
        return [], " (no adjustable effort in the snapshot)"
    return levels, f" for {selected}"


def _choose_preference(
    backend: str,
    field: str,
    saved: str | None,
    candidates: list[str],
    *,
    keep: bool = True,
) -> str:
    choices = [("native", "Native default")]
    if keep:
        current = "native default" if saved is None else repr(saved)
        choices.insert(0, ("keep", f"Keep current ({current})"))
    else:
        field += " · current effort will be cleared unless replaced"
    choices.extend((f"value:{candidate}", candidate) for candidate in candidates)
    title = FormattedText(
        [("", "Select "), _worker_fragment(backend), ("", f" {field}")]
    )
    return _choose(title, choices)


def _preference_value(choice: str) -> str | None:
    return choice.removeprefix("value:") if choice != "native" else None


def _ask[T](
    prompt: str | FormattedText,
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
