import fcntl
import json
import os
import re
import tomllib
from collections.abc import Collection, Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, time
from pathlib import Path
from tempfile import NamedTemporaryFile

from pydantic import Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from drydock_agents.core.errors import WorkerError, diagnostic
from drydock_agents.core import profiles


BACKENDS_ENV = "DRY_WORKER_BACKENDS"


@dataclass(frozen=True)
class BackendDefaults:
    model: str | None = None
    effort: str | None = None


@dataclass(frozen=True)
class DefaultEdits:
    fields: dict[str, str | None]
    compatible_efforts: tuple[str, ...] = ()


def _defaults_error(path: Path, field: str, reason: str) -> WorkerError:
    return WorkerError(
        diagnostic(
            "configuration_invalid",
            path=path,
            setting=field,
            field=field,
            reason=f"{field}: {reason}",
        )
    )


def _backend_defaults(data: dict, path: Path, backend: str) -> BackendDefaults:
    backends = data.get("backends", {})
    if not isinstance(backends, dict):
        raise _defaults_error(path, "backends", "expected a table")
    values = backends.get(backend, {})
    if not isinstance(values, dict):
        raise _defaults_error(path, f"backends.{backend}", "expected a table")
    defaults = {}
    for field in ("model", "effort"):
        if field in values:
            value = values[field]
            if not isinstance(value, str) or not value.strip() or "\0" in value:
                raise _defaults_error(
                    path,
                    f"backends.{backend}.{field}",
                    "expected a nonblank string without NUL",
                )
            defaults[field] = value
    return BackendDefaults(**defaults)


def load_backend_defaults(backend: str) -> BackendDefaults:
    path = profiles.profile_root() / "config.toml"
    try:
        data = _read_account_config(path)
    except (OSError, ValueError) as exc:
        raise _defaults_error(
            path, "backends", f"could not read {path}: {exc}"
        ) from exc
    return _backend_defaults(data, path, backend)


def _selection_error(setting: str, reason: str) -> WorkerError:
    return WorkerError(
        diagnostic(
            "backend_selection_invalid",
            setting=setting,
            reason=reason,
            field=setting,
        )
    )


def validate_backends(
    names: object, supported: Collection[str], setting: str
) -> tuple[str, ...]:
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        raise _selection_error(setting, "expected a list of backend names")
    for name in names:
        if name not in supported:
            raise _selection_error(setting, f"unknown or unsupported backend {name!r}")
    return tuple(dict.fromkeys(names))


def parse_backends(
    value: str, supported: Collection[str], setting: str
) -> tuple[str, ...]:
    names = [name.strip() for name in value.split(",")] if value.strip() else []
    return validate_backends(names, supported, setting)


def load_enabled_backends(
    supported: Collection[str], *, override: str | None
) -> tuple[str, ...] | None:
    if override is not None:
        return parse_backends(override, supported, BACKENDS_ENV)
    path = profiles.profile_root() / "config.toml"
    return _enabled_backends(_read_selection(path), path, supported)


def _enabled_backends(
    data: dict, path: Path, supported: Collection[str]
) -> tuple[str, ...] | None:
    if "enabled_backends" not in data:
        return None
    return validate_backends(
        data["enabled_backends"], supported, f"{path} (enabled_backends)"
    )


@contextmanager
def _locked_selection() -> Generator[Path]:
    root = profiles.profile_root()
    path = root / "config.toml"
    try:
        profiles.private_directory(root, create=True)
        # The directory stays in place across atomic replacements of config.toml.
        lock = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield path
        finally:
            os.close(lock)
    except OSError as exc:
        raise _selection_error(
            str(path), "could not save the backend selection"
        ) from exc


def update_enabled_backends(
    supported: Collection[str],
    selected: list[str],
    *,
    disable: bool,
    defaults_edits: dict[str, DefaultEdits] | None = None,
) -> Path | None:
    if not selected:
        return None
    with _locked_selection() as path:
        data = _read_selection(path)
        current = _enabled_backends(data, path, supported)
        if disable:
            names = tuple(name for name in (current or ()) if name not in selected)
            if current is None:
                return None
        else:
            names = tuple(dict.fromkeys((*current, *selected) if current else selected))
        changed = names != current
        if changed:
            data["enabled_backends"] = list(names)
        for backend, edit in (defaults_edits or {}).items():
            before = _backend_defaults(data, path, backend)
            fields = edit.fields
            if (
                "effort" not in fields
                and fields.get("model", before.model) != before.model
                and before.effort is not None
                and before.effort not in edit.compatible_efforts
            ):
                fields = {**fields, "effort": None}
            for field, value in fields.items():
                if value == getattr(before, field):
                    continue
                table = data.setdefault("backends", {}).setdefault(backend, {})
                if value is None:
                    del table[field]
                else:
                    table[field] = value
                changed = True
        if changed:
            _write_config(path, data)
            return path
        return None


def initialize_enabled_backends(
    supported: Collection[str], selected: list[str]
) -> tuple[str, ...]:
    names = validate_backends(selected, supported, "enabled_backends")
    if not names:
        raise _selection_error("enabled_backends", "select at least one backend")
    with _locked_selection() as path:
        data = _read_selection(path)
        current = _enabled_backends(data, path, supported)
        if current is not None:
            return current
        data["enabled_backends"] = list(names)
        _write_config(path, data)
        return names


def _read_account_config(path: Path) -> dict:
    try:
        with path.open("rb") as file:
            return tomllib.load(file)
    except FileNotFoundError:
        return {}


def _read_selection(path: Path) -> dict:
    try:
        return _read_account_config(path)
    except (OSError, ValueError) as exc:
        raise _selection_error(
            f"{path} (enabled_backends)",
            f"could not read the backend selection file: {exc}",
        ) from exc


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False).replace("\x7f", r"\u007f")


def _toml_key(key: str) -> str:
    return key if re.fullmatch(r"[A-Za-z0-9_-]+", key) else _toml_string(key)


def _toml_value(value: object) -> str:
    # Keep every TOML value parsed by tomllib, including values in user-owned tables.
    if isinstance(value, str):
        return _toml_string(value)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, list):
        return "[" + ", ".join(map(_toml_value, value)) + "]"
    if isinstance(value, dict):
        fields = (
            f"{_toml_key(key)} = {_toml_value(item)}" for key, item in value.items()
        )
        return "{" + ", ".join(fields) + "}"
    raise TypeError(f"Unsupported TOML value: {type(value).__name__}")


def _toml_lines(data: dict, prefix: str = "") -> Iterator[str]:
    if prefix:
        yield f"\n[{prefix}]\n"
    for key, value in data.items():
        if not isinstance(value, dict):
            yield f"{_toml_key(key)} = {_toml_value(value)}\n"
    for key, value in data.items():
        if isinstance(value, dict):
            name = _toml_key(key)
            yield from _toml_lines(value, f"{prefix}.{name}" if prefix else name)


def _write_config(path: Path, data: dict) -> None:
    temporary = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=".config-", delete=False
        ) as file:
            temporary = Path(file.name)
            file.writelines(_toml_lines(data))
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DRY_WORKER_", extra="forbid")
    workspace_root: Path = Field(
        default_factory=lambda: profiles.account_home() / ".cache/dry-worker/workspaces"
    )
    max_workers: int = Field(default=4, ge=1)

    @classmethod
    def load(cls) -> Settings:
        path = Path(
            os.environ.get(
                "DRY_WORKER_CONFIG",
                profiles.account_home() / ".config/dry-worker/config.toml",
            )
        )
        try:
            values = {}
            if "DRY_WORKER_CONFIG" in os.environ or path.exists():
                with path.open("rb") as file:
                    values = tomllib.load(file)
            # Older runner configs may contain model overrides now owned by the harness.
            values.pop("backends", None)
            values.pop("probe_url", None)
            values.pop("web_domains", None)
            old_root = values.pop("state_dir", os.environ.get("DRY_WORKER_STATE_DIR"))
            if (
                old_root
                and "workspace_root" not in values
                and "DRY_WORKER_WORKSPACE_ROOT" not in os.environ
            ):
                if not isinstance(old_root, str):
                    raise WorkerError(
                        diagnostic(
                            "configuration_invalid",
                            reason="state_dir must be a directory path",
                            setting="state_dir",
                            field="state_dir",
                            path=path,
                        )
                    )
                values["workspace_root"] = Path(old_root) / "workspaces"
            return cls(**values)
        except ValidationError as exc:
            issue = exc.errors(
                include_url=False, include_input=False, include_context=False
            )[0]
            field = ".".join(map(str, issue["loc"]))
            raise WorkerError(
                diagnostic(
                    "configuration_invalid",
                    reason=f"{field}: {issue['msg']}",
                    setting=field,
                    field=field,
                    path=path,
                    detail=issue["msg"],
                )
            ) from exc
        except (OSError, ValueError) as exc:
            raise WorkerError(
                diagnostic(
                    "configuration_invalid",
                    reason="the settings could not be read or parsed",
                    setting="the settings",
                    path=path,
                    detail=str(exc),
                )
            ) from exc


def guard_recursion() -> None:
    if os.environ.get("DRY_WORKER_DEPTH") not in (None, "", "0"):
        raise WorkerError(diagnostic("recursive_dispatch"))
