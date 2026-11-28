"""Verify agy refuses auth without a controlling terminal or inherited account."""

import os
import shutil

import pytest

from drydock_agents.core.adapter import Command
from drydock_agents.core.execution import run_process
from drydock_agents.core.profiles import profile_command
from drydock_agents.core.schemas import Status, TaskResult

pytestmark = pytest.mark.skipif(
    os.environ.get("DRY_WORKER_TEST_NATIVE_AGY") != "1",
    reason="opt in to installed agy detached authentication refusal",
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "argv",
    [
        (
            "-p",
            "/permissions",
            "--output-format",
            "json",
            "--settings",
            '{"disableSlashCommands":false}',
        ),
        ("--input-format", "stream-json", "--output-format", "stream-json"),
    ],
)
async def test_native_agy_requires_auth_without_starting_login(
    account_profiles, tmp_path, argv
):
    executable = shutil.which("agy")
    assert executable is not None
    task = TaskResult(
        status=Status.PREPARING,
        backend="agy",
        executable=executable,
        config_dir=str(account_profiles / "agy"),
        host="test",
        timeout_s=900,
        effort="backend_default",
        web=False,
    )
    output = await run_process(
        profile_command(Command((executable, *argv), tmp_path), task)
    )
    combined = (output.stdout + output.stderr).lower()
    assert output.returncode != 0 and b"authentication required" in combined
    assert not any(
        bad in combined
        for bad in (
            b"launching browser",
            b"enter the authorization code",
            b"accounts.google.com/o/oauth2",
        )
    )
