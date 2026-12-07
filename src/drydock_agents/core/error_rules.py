"""Composable conditions and ordered rules for native error classification."""

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from typing import Literal

from drydock_agents.core.errors import Diagnostic, diagnostic
from drydock_agents.core.schemas import TaskResult

UNVERIFIED = "unverified: carried over from the rules before this change"


@dataclass(frozen=True)
class NativeError:
    text: str
    fields: Mapping[str, object] = dataclass_field(default_factory=dict)
    resume: bool = False


Matcher = Callable[[NativeError], bool]


@dataclass(frozen=True)
class ErrorRule:
    code: str
    when: Matcher
    source: str
    field: Literal["model", "effort", "session_id"] | None = None
    layer: str = "harness"
    include_model: bool = True
    context: Mapping[str, object] = dataclass_field(default_factory=dict)


def contains(*phrases: str) -> Matcher:
    def match(native: NativeError) -> bool:
        text = native.text.lower()
        return any(phrase in text for phrase in phrases)

    return match


def starts_with(prefix: str) -> Matcher:
    return lambda native: native.text.lower().startswith(prefix)


def pattern(regex: str) -> Matcher:
    compiled = re.compile(regex, re.IGNORECASE)
    return lambda native: compiled.search(native.text) is not None


def field_in(name: str, *values: object) -> Matcher:
    def match(native: NativeError) -> bool:
        if name not in native.fields:
            return False
        value = native.fields[name]
        if isinstance(value, tuple):
            return any(item in values for item in value)
        return value in values

    return match


def all_of(*matchers: Matcher) -> Matcher:
    return lambda native: all(matcher(native) for matcher in matchers)


def any_of(*matchers: Matcher) -> Matcher:
    return lambda native: any(matcher(native) for matcher in matchers)


def resuming(matcher: Matcher) -> Matcher:
    return lambda native: native.resume and matcher(native)


def classify(
    rules: Sequence[ErrorRule], native: NativeError, task: TaskResult
) -> Diagnostic:
    for rule in rules:
        if not rule.when(native):
            continue
        value = None
        if rule.field == "model":
            value = task.model
        elif rule.field == "effort":
            value = task.effort
        context: dict[str, object] = {
            "detail": native.text,
            "backend": task.backend,
            "host": task.host,
            "layer": rule.layer,
            "field": rule.field,
            "value": value,
        }
        if rule.include_model:
            context["model"] = task.model
        context.update(rule.context)
        return diagnostic(rule.code, **context)
    return diagnostic(
        "worker_failed",
        detail=native.text,
        backend=task.backend,
        host=task.host,
        layer="harness",
        field=None,
        value=None,
        model=task.model,
    )


def matches(rules: Sequence[ErrorRule], code: str, native: NativeError) -> bool:
    return any(rule.code == code and rule.when(native) for rule in rules)
