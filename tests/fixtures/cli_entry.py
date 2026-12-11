"""Launch the real CLI with explicit test account and fixture hooks."""

import os
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from drydock_agents.adapters.agy import hooks as agy_hooks
from drydock_agents.core import profiles
from drydock_agents.core.runner import Runner
from drydock_agents.interfaces import init_ui
from drydock_agents.interfaces.cli import main as cli_main


def main() -> None:
    with ExitStack() as hooks:
        hooks.enter_context(
            patch.object(
                profiles,
                "account_home",
                return_value=Path(os.environ["FIXTURE_ACCOUNT_HOME"]),
            )
        )
        if agy_platform := os.environ.get("FIXTURE_AGY_WEB_HOOK_PLATFORM"):
            hooks.enter_context(
                patch.object(agy_hooks, "sys", SimpleNamespace(platform=agy_platform))
            )
        if os.environ.get("FIXTURE_BROWSER_MODULES"):
            from browser_dispatch import install

            install()
        if models_root := os.environ.get("FIXTURE_MODELS_ROOT"):
            hooks.enter_context(
                patch.object(init_ui, "files", return_value=Path(models_root))
            )
        if request_log := os.environ.get("FIXTURE_CORE_REQUEST_LOG"):
            run_round = Runner.run

            async def capture_round(self, request, **kwargs):
                with open(request_log, "a", encoding="utf-8") as log:
                    log.write(request.model_dump_json() + "\n")
                return await run_round(self, request, **kwargs)

            hooks.enter_context(patch.object(Runner, "run", capture_round))
        cli_main()


if __name__ == "__main__":
    main()
