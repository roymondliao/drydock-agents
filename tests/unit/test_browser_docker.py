import json
import os
import stat

import pytest

from drydock_agents.core import profiles
from drydock_agents.core.adapter import Output
from drydock_agents.core.browser import docker
from drydock_agents.core.execution import command_environment


@pytest.fixture
def host(tmp_path, monkeypatch):
    home = tmp_path / "account"
    home.mkdir()
    monkeypatch.setattr(profiles, "account_home", lambda: home)
    cli_dir = tmp_path / "admin tools"
    cli_dir.mkdir()
    cli = cli_dir / "docker"
    cli.write_text("fixture")
    cli.chmod(0o700)
    monkeypatch.setenv("PATH", str(cli_dir))
    project = tmp_path / "project"
    project.mkdir()
    for env in (
        "DOCKER_HOST",
        "DOCKER_CONTEXT",
        "DOCKER_CONFIG",
        "DOCKER_API_VERSION",
        "HTTP_PROXY",
    ):
        monkeypatch.setenv(env, "untrusted-selector")
    return cli, project, tmp_path


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "remote", (None, "ssh://docker@example.test", "tcp://127.0.0.1:2375")
)
async def test_docker_driver_pins_the_host_selected_local_context(
    host, monkeypatch, remote
):
    cli, project, root = host
    endpoint = root / "selected non-default.sock"
    endpoint.touch()
    monkeypatch.setattr(stat, "S_ISSOCK", lambda mode: stat.S_ISREG(mode))
    calls = []
    image_id = "sha256:" + "a" * 64

    async def fake(command):
        assert command_environment(command) == {
            "PATH": os.defpath,
            "HOME": str(profiles.account_home()),
        }
        assert command.argv[0] == str(cli)
        calls.append(command.argv)
        match command.argv[3:]:
            case ("context", "show"):
                text = "named-local\n"
            case ("context", "inspect", "--format", _, "--", "named-local"):
                text = (remote or f"unix://{endpoint}") + '\n"<IN MEMORY>"'
            case ("--host", _, "info", "--format", _):
                text = "linux aarch64"
            case (
                "--host",
                _,
                "image",
                "inspect",
                "--format",
                _,
                "--",
                "configured:local",
            ):
                text = f"{image_id} linux arm64 null"
            case _:
                pytest.fail(command.argv)
        return Output(text.encode(), b"", 0)

    async def probe(self, name, snapshot, raw, argv, log):
        flags = self._create_args(name, snapshot, raw, argv)
        assert "--pull=never" in flags
        assert "--network=none" in flags
        assert flags[-6] == "--entrypoint=/bin/sh"
        assert flags[-5] == image_id
        return 0

    monkeypatch.setattr(docker, "run_process", fake)
    monkeypatch.setattr(docker.DockerDriver, "run", probe)
    driver = docker.DockerDriver(root, (project,))
    if remote:
        with pytest.raises(docker.DockerError, match="local UNIX"):
            await driver.prepare(
                "configured:local", "test-prepare", project, project, "node"
            )
        assert len(calls) == 2
    else:
        await driver.prepare(
            "configured:local", "test-prepare", project, project, "node"
        )
        assert len(calls) == 4
        for command in calls[2:]:
            assert command[1:5] == (
                "--config",
                str(root / "docker-config"),
                "--host",
                f"unix://{endpoint}",
            )


def test_docker_cli_from_caller_writable_path_is_rejected(host):
    cli, _, root = host
    with pytest.raises(ValueError, match="overlaps"):
        docker.DockerDriver(root, (cli.parent,))


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ("endpoint", "metadata"))
async def test_docker_context_path_under_caller_scope_is_rejected(
    host, monkeypatch, path
):
    _, project, root = host
    endpoint = (project if path == "endpoint" else root) / "selected.sock"
    endpoint.touch()

    async def fake(command):
        metadata = json.dumps(str(project) if path == "metadata" else "<IN MEMORY>")
        text = (
            "selected"
            if command.argv[-1] == "show"
            else f"unix://{endpoint}\n{metadata}"
        )
        return Output(text.encode(), b"", 0)

    monkeypatch.setattr(docker, "run_process", fake)
    driver = docker.DockerDriver(root, (project,))
    with pytest.raises(ValueError, match="overlaps"):
        await driver.prepare(
            "configured:local", "test-prepare", project, project, "node"
        )
