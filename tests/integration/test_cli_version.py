"""The installed entry point reports the package version without any setup."""

import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

ENTRY = Path(sys.executable).with_name("dry-worker")


def run(*args: str, home: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [ENTRY, *args],
        env={"HOME": str(home), "PATH": ""},
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_version_needs_no_worker_or_profile(tmp_path: Path) -> None:
    result = run("--version", home=tmp_path)

    assert (result.returncode, result.stderr) == (0, "")
    assert result.stdout == f"dry-worker {version('drydock-agents')}\n"
    assert not list(tmp_path.iterdir())


def test_no_arguments_still_show_help(tmp_path: Path) -> None:
    result = run(home=tmp_path)

    assert result.returncode == 2
    assert "Usage: dry-worker" in result.stdout + result.stderr
    assert "--version" in result.stdout + result.stderr
