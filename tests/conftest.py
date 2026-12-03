import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from drydock_agents.core import profiles

FIXTURES = Path(__file__).parent / "fixtures"
CLI = [
    sys.executable,
    "-c",
    r"""
import os
from pathlib import Path
from drydock_agents.core import profiles
from drydock_agents.core.runner import Runner
from drydock_agents.interfaces.cli import main
profiles.account_home = lambda: Path(os.environ["FIXTURE_ACCOUNT_HOME"])
if fixture_modules := os.environ.get("FIXTURE_BROWSER_MODULES"):
    import sys
    sys.path.insert(0, fixture_modules)
    from browser_dispatch import install
    install()
if request_log := os.environ.get("FIXTURE_CORE_REQUEST_LOG"):
    run_round = Runner.run

    async def capture_round(self, request, **kwargs):
        with open(request_log, "a", encoding="utf-8") as log:
            log.write(request.model_dump_json() + "\n")
        return await run_round(self, request, **kwargs)

    Runner.run = capture_round
main()
""",
]


@pytest.fixture
def account_profiles(tmp_path, monkeypatch):
    home = tmp_path / "account"
    home.mkdir()
    root = home / ".drydock-agents"
    root.mkdir(mode=0o700)
    for backend in ("claude", "codex", "agy"):
        (root / backend).mkdir(mode=0o700)
    monkeypatch.setenv("FIXTURE_ACCOUNT_HOME", str(home))
    monkeypatch.setattr(profiles, "account_home", lambda: home)
    return root


@pytest.fixture
def fixture_env(tmp_path, monkeypatch, account_profiles):
    executables = tmp_path / "bin"
    executables.mkdir()
    claude = executables / "claude"
    claude.write_text(
        "#!/bin/sh\nexec "
        + shlex.join([sys.executable, str(FIXTURES / "worker.py")])
        + ' "$@"\n',
        encoding="utf-8",
    )
    claude.chmod(0o700)
    settings = tmp_path / "settings.toml"
    settings.write_text(
        '[backends.claude]\nmodel = "claude-sonnet-4-6"\neffort = "medium"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("DRY_WORKER_CONFIG", str(settings))
    monkeypatch.setenv("DRY_WORKER_WORKSPACE_ROOT", str(tmp_path / "workspaces"))
    monkeypatch.setenv("PATH", str(executables))
    monkeypatch.delenv("DRY_WORKER_DEPTH", raising=False)
    monkeypatch.delenv("DRY_WORKER_BACKENDS", raising=False)
    return tmp_path


@pytest.fixture
def worker_cli(fixture_env):
    def run(*args, prompt=None):
        return subprocess.run(
            [*CLI, *args],
            cwd=fixture_env,
            input=prompt,
            capture_output=True,
            check=False,
            timeout=15,
        )

    return run


@pytest.fixture
def fixture_entry():
    return CLI


@pytest.fixture
def wait_for_child():
    import asyncio

    async def wait_for(path: Path) -> int:
        async with asyncio.timeout(5):
            while not path.exists() or not (value := path.read_text().strip()):
                await asyncio.sleep(0.02)
        return int(value)

    return wait_for


@pytest.fixture
def assert_reaped():
    def check(pid: int) -> None:
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)

    return check
