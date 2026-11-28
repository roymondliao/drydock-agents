import os
import tomllib
from pathlib import Path

from pydantic import Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from drydock_agents.core.errors import WorkerError, diagnostic
from drydock_agents.core import profiles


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
