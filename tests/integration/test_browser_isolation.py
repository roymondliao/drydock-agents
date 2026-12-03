"""TASK-001's local Docker experiment. The test does not pull or build images."""

import json
import os
import shutil
import socket
import stat
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.request import ProxyHandler, build_opener
from uuid import uuid4
from zipfile import ZipFile

import pytest

FIXTURE = Path(__file__).parents[1] / "fixtures/browser_e2e"


def fixture_snapshot(source: Path, destination: Path) -> None:
    """Copy the two known inputs, rejecting special entries before mounting."""
    if source.is_symlink() or os.path.ismount(source):
        raise ValueError(f"unexpected fixture root: {source}")
    expected = {"index.html", "login.cjs"}
    for path in source.iterdir():
        info = path.lstat()
        if (
            path.name not in expected
            or not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or os.path.ismount(path)
        ):
            raise ValueError(f"unexpected fixture input: {path.name}")
    destination.mkdir(mode=0o755)
    for name in sorted(expected):
        fd = os.open(source / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as original:
            info = os.fstat(original.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError(f"unexpected fixture input: {name}")
            with (destination / name).open("wb") as copied:
                shutil.copyfileobj(original, copied)
        (destination / name).chmod(0o644)


@pytest.fixture
def worktree(tmp_path):
    path = tmp_path / "worktree"
    path.mkdir()
    for file in ("index.html", "login.cjs"):
        shutil.copyfile(FIXTURE / file, path / file)
    return path


@pytest.mark.parametrize(
    "entry", ["engine.sock", "profile-link", "profile", "hardlink"]
)
def test_fixture_snapshot_rejects_unsafe_inputs(worktree, entry):
    sensitive = worktree.parent / "host-only"
    sensitive.write_text("synthetic host-only data")
    path = worktree / entry
    with socket.socket(socket.AF_UNIX) as engine:
        if entry == "engine.sock":
            # Darwin sockaddr_un is short. The actual socket entry must be in worktree.
            previous = Path.cwd()
            try:
                os.chdir(worktree)
                engine.bind(path.name)
            except PermissionError:
                if os.environ.get("DRY_WORKER_TEST_BROWSER_IMAGE"):
                    raise
                pytest.skip("host sandbox denies creating the fixture UNIX socket")
            finally:
                os.chdir(previous)
        elif entry == "profile-link":
            path.symlink_to(sensitive)
        elif entry == "profile":
            path.mkdir()
            shutil.copyfile(sensitive, path / "credential")
        else:
            (worktree / "index.html").unlink()
            os.link(sensitive, worktree / "index.html")
        output = worktree.parent / "snapshot"
        with pytest.raises(ValueError, match="unexpected fixture input"):
            fixture_snapshot(worktree, output)
        assert not output.exists()


class HostControl(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"HOST_CONTROL_REACHABLE")


def reachable_control_address(docker, image, port):
    # This positive control runs only trusted image code and has no project mounts.
    script = """
const dns = require('node:dns/promises');
const assert = require('node:assert/strict');
(async () => {
  const { address } = await dns.lookup('host.docker.internal', {family: 4});
  const url = 'http://' + address + ':' + process.argv[1] + '/';
  const response = await fetch(url, {signal: AbortSignal.timeout(3000)});
  assert.equal(await response.text(), 'HOST_CONTROL_REACHABLE');
  console.log(address);
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    return subprocess.check_output(
        [
            *docker,
            "run",
            "--rm",
            "--pull=never",
            "--network=bridge",
            "--read-only",
            "--user=1000:1000",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--entrypoint",
            "node",
            image,
            "-e",
            script,
            str(port),
        ],
        text=True,
        timeout=15,
    ).strip()


@pytest.mark.skipif(
    not os.environ.get("DRY_WORKER_TEST_BROWSER_IMAGE"),
    reason="set DRY_WORKER_TEST_BROWSER_IMAGE to an already-loaded fixture image",
)
def test_docker_login_and_network_isolation(worktree):
    context = subprocess.check_output(["docker", "context", "show"], text=True).strip()
    docker = ["docker", "--context", context]
    endpoint = subprocess.check_output(
        [*docker, "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
        text=True,
    ).strip()
    assert endpoint.startswith("unix:///"), endpoint
    image, os_arch = (
        subprocess.check_output(
            [
                *docker,
                "image",
                "inspect",
                "--format",
                "{{.Id}} {{.Os}}/{{.Architecture}}",
                os.environ["DRY_WORKER_TEST_BROWSER_IMAGE"],
            ],
            text=True,
        )
        .strip()
        .split()
    )
    assert image.startswith("sha256:") and os_arch.startswith("linux/")
    version = subprocess.check_output(
        [*docker, "version", "--format", "{{.Server.Version}}"], text=True
    ).strip()
    print(f"DOCKER server={version} context={context} image={image} platform={os_arch}")

    with ThreadingHTTPServer(("0.0.0.0", 0), HostControl) as control:
        thread = Thread(target=control.serve_forever, daemon=True)
        thread.start()
        try:
            port = control.server_port
            url = f"http://127.0.0.1:{port}/"
            with build_opener(ProxyHandler({})).open(url, timeout=3) as response:
                assert response.read() == b"HOST_CONTROL_REACHABLE"
            print(f"HOST_REACHABLE {url}")
            address = reachable_control_address(docker, image, port)
            print(f"HOST_REACHABLE_FROM_BRIDGE http://{address}:{port}/")
            for number, (expected, exit_code) in enumerate(
                (("Login broken", 1), ("Login ready", 0)), start=1
            ):
                attempt = worktree.parent / f"attempt-{number}"
                attempt.mkdir()
                snapshot = attempt / "project"
                fixture_snapshot(worktree, snapshot)
                artifacts = attempt / "artifacts"
                artifacts.mkdir()
                # The disposable output bind must be writable by the container UID.
                artifacts.chmod(0o777)
                name = f"drydock-browser-fixture-{uuid4().hex}"
                command = [
                    *docker,
                    "run",
                    "--rm",
                    "--pull=never",
                    "--name",
                    name,
                    "--init",
                    "--network=none",
                    "--read-only",
                    "--user=1000:1000",
                    "--cap-drop=ALL",
                    "--security-opt=no-new-privileges",
                    "--pids-limit=256",
                    "--memory=1g",
                    "--shm-size=128m",
                    "--tmpfs",
                    "/tmp:rw,nosuid,nodev,mode=1777",
                    "--mount",
                    f"type=bind,src={snapshot},dst=/worktree,readonly,bind-recursive=disabled",
                    "--mount",
                    f"type=bind,src={artifacts},dst=/artifacts,bind-recursive=disabled",
                    "--workdir",
                    "/worktree",
                    "--env",
                    "HOME=/tmp",
                    "--entrypoint",
                    "node",
                    image,
                    "login.cjs",
                    str(port),
                    address,
                ]
                try:
                    result = subprocess.run(
                        command,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        timeout=45,
                    )
                except subprocess.TimeoutExpired:
                    subprocess.run(
                        [*docker, "rm", "-f", name], capture_output=True, timeout=10
                    )
                    raise
                (attempt / "output.log").write_text(result.stdout)
                trace = artifacts / "trace.zip"
                print(
                    json.dumps(
                        {
                            "attempt": number,
                            "exit_code": result.returncode,
                            "trace": str(trace),
                            "log": str(attempt / "output.log"),
                        }
                    )
                )
                print(result.stdout, end="")
                assert result.returncode == exit_code, result.stdout
                assert f"LOGIN={expected}" in result.stdout
                assert result.stdout.count("HOST_DENIED ") == 3
                with ZipFile(trace) as zipped:
                    assert zipped.testzip() is None
                    assert any(name.endswith(".trace") for name in zipped.namelist())
                page = worktree / "index.html"
                if number == 1:
                    page.write_text(page.read_text().replace(expected, "Login ready"))
        finally:
            control.shutdown()
            thread.join()
