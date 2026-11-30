import fcntl
import json
import os
import tomllib
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile

from pydantic import Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from drydock_agents.core.errors import WorkerError, diagnostic
from drydock_agents.core import profiles


BACKENDS_ENV = "DRY_WORKER_BACKENDS"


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
    try:
        with path.open("rb") as file:
            data = tomllib.load(file)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise _selection_error(
            str(path), "could not read the backend selection file"
        ) from exc
    if "enabled_backends" not in data:
        return None
    return validate_backends(
        data["enabled_backends"], supported, f"{path} (enabled_backends)"
    )


@contextmanager
def _locked_selection() -> Iterator[Path]:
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
    supported: Collection[str], selected: list[str], *, disable: bool
) -> Path | None:
    if not selected:
        return None
    with _locked_selection() as path:
        current = load_enabled_backends(supported, override=None)
        if disable:
            names = tuple(name for name in (current or ()) if name not in selected)
            if current is None:
                return None
        else:
            names = tuple(dict.fromkeys((*current, *selected) if current else selected))
        if names == current:
            return None
        _write_enabled_backends(path, names)
        return path


def initialize_enabled_backends(
    supported: Collection[str], selected: list[str]
) -> tuple[str, ...]:
    names = validate_backends(selected, supported, "enabled_backends")
    if not names:
        raise _selection_error("enabled_backends", "select at least one backend")
    with _locked_selection() as path:
        current = load_enabled_backends(supported, override=None)
        if current is not None:
            return current
        _write_enabled_backends(path, names)
        return names


def _write_enabled_backends(path: Path, names: tuple[str, ...]) -> None:
    temporary = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=".config-", delete=False
        ) as file:
            temporary = Path(file.name)
            file.write(f"enabled_backends = {json.dumps(names)}\n")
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
