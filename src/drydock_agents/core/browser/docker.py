"""Run a fixed argv in an already-loaded image on the local Docker socket."""

import asyncio
import json
import os
import re
import shutil
import stat
import sys
from pathlib import Path

from drydock_agents.core import profiles
from drydock_agents.core.adapter import Command, Output
from drydock_agents.core.browser.files import check_disjoint
from drydock_agents.core.execution import _await_cleanup, _reap_group, run_process

CONTROL_TIMEOUT = 15
ARTIFACTS = "/artifacts"
WORKTREE = "/worktree"
PREFLIGHT = r"""
test_executable() {
    case $1 in
        */*) test -f "$1" && test -x "$1";;
        -*) return 1;;
        *) path=$(command -v "$1") && test -f "$path" && test -x "$path";;
    esac
}
chromium() {
    case $1 in /*) ;; *) return 1;; esac
    browser=$(PATH=/usr/bin:/bin readlink -f -- "$1") || return 1
    case $browser in
        /worktree|/worktree/*|/artifacts|/artifacts/*|/tmp|/tmp/*|/dev/*|/proc/*|/sys/*)
            return 1;;
    esac
    test -f "$browser" && test -x "$browser" && "$browser" --version >/dev/null 2>&1
}
test_executable "$1" || exit 41
if [ -n "${DRY_WORKER_CHROMIUM_EXECUTABLE:-}" ]; then
    chromium "$DRY_WORKER_CHROMIUM_EXECUTABLE" || exit 42
    exit 0
fi
for browser in /usr/bin/chromium /usr/bin/chromium-browser /usr/bin/google-chrome \
    /ms-playwright/chromium-*/chrome-linux*/chrome \
    /ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell
do
    chromium "$browser" && exit 0
done
exit 42
"""


class DockerError(RuntimeError):
    pass


class DockerCleanupError(DockerError):
    pass


class DockerDriver:
    def __init__(self, root: Path, excluded: tuple[Path, ...]):
        host_path = os.environ.get("PATH", os.defpath)
        docker = shutil.which("docker", path=host_path)
        if docker is None:
            raise DockerError("Docker CLI is unavailable on the host PATH")
        candidate = Path(docker).absolute()
        executable = candidate.resolve(strict=True)
        check_disjoint(candidate, excluded)
        check_disjoint(executable, excluded)
        home = profiles.account_home().resolve(strict=True)
        self._host_config = home / ".docker"
        for path in (
            self._host_config,
            self._host_config / "config.json",
            self._host_config / "contexts",
        ):
            check_disjoint(path, excluded)
            check_disjoint(path.resolve(), excluded)
        self._cli = (str(executable), "--config", str(self._host_config))
        self._root = root
        # No ambient Docker selectors, auth, proxy config, or plugins in container calls.
        self._env = {"PATH": os.defpath, "HOME": str(home)}
        self._excluded = excluded
        self._container_user = (
            f"{os.getuid()}:{os.getgid()}"
            if sys.platform == "linux" and os.getuid() != 0
            else "1000:1000"
        )
        self._image: str | None = None

    async def _call(self, *args: str) -> Output:
        async with asyncio.timeout(CONTROL_TIMEOUT):
            return await run_process(
                Command(
                    (*self._cli, *args),
                    self._root,
                    env_overrides=self._env,
                    env_remove=frozenset(os.environ),
                )
            )

    async def _checked(self, stage: str, *args: str) -> str:
        result = await self._call(*args)
        if result.returncode:
            raise DockerError(
                f"Docker {stage} failed: {result.stderr[-2048:].decode(errors='replace').strip()}"
            )
        return result.stdout.decode("utf-8").strip()

    async def prepare(
        self, image: str, name: str, snapshot: Path, raw: Path, executable: str
    ) -> None:
        context = await self._checked("context selection", "context", "show")
        selected = await self._checked(
            "context inspection",
            "context",
            "inspect",
            "--format",
            r'{{.Endpoints.docker.Host}}{{"\n"}}{{json .Storage.MetadataPath}}',
            "--",
            context,
        )
        endpoint, metadata_json = selected.split("\n", maxsplit=1)
        if not endpoint.startswith("unix:///"):
            raise DockerError(
                "The selected Docker context must use a local UNIX endpoint"
            )
        metadata = Path(json.loads(metadata_json))
        if metadata.is_absolute():
            for path in (metadata, metadata / "meta.json"):
                check_disjoint(path, self._excluded)
                check_disjoint(path.resolve(), self._excluded)
        candidate = Path(endpoint.removeprefix("unix://"))
        socket = candidate.resolve(strict=True)
        check_disjoint(candidate, self._excluded)
        check_disjoint(socket, self._excluded)
        if not stat.S_ISSOCK(socket.stat().st_mode):
            raise DockerError("The selected Docker endpoint is not a UNIX socket")
        config = self._root / "docker-config"
        config.mkdir(mode=0o700)
        self._cli = (
            self._cli[0],
            "--config",
            str(config),
            "--host",
            f"unix://{socket}",
        )
        engine = await self._checked(
            "engine check", "info", "--format", "{{.OSType}} {{.Architecture}}"
        )
        host_os, host_arch = engine.split()
        host_arch = {"aarch64": "arm64", "x86_64": "amd64"}.get(host_arch, host_arch)
        image_row = await self._checked(
            "local image inspection",
            "image",
            "inspect",
            "--format",
            '{{.Id}} {{.Os}} {{.Architecture}} {{json (index .Config "Volumes")}}',
            "--",
            image,
        )
        image_id, image_os, image_arch, volumes = image_row.split(maxsplit=3)
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", image_id):
            raise DockerError("Docker did not return an immutable image ID")
        if image_os != "linux" or (host_os, host_arch) != (image_os, image_arch):
            raise DockerError(
                f"Incompatible image platform: {image_os}/{image_arch} on {engine}"
            )
        if json.loads(volumes):
            raise DockerError("The browser image declares additional writable volumes")
        self._image = image_id
        # Check dependencies under the test container policy without running project code.
        log = raw.parent / "prepare.log"
        async with asyncio.timeout(CONTROL_TIMEOUT * 2):
            code = await self.run(
                name, snapshot, raw, ("/bin/sh", "-c", PREFLIGHT, "sh", executable), log
            )
        if code == 41:
            raise DockerError(
                f"Test executable is unavailable in the isolated worktree: {executable!r}"
            )
        if code == 42:
            raise DockerError(
                "Chromium is unavailable in the isolated image. Install a supported "
                "browser or set DRY_WORKER_CHROMIUM_EXECUTABLE to its absolute image path."
            )
        if code != 0:
            raise DockerError(f"The browser image preflight exited with code {code}")

    def _create_args(
        self, name: str, snapshot: Path, raw: Path, argv: tuple[str, ...]
    ) -> tuple[str, ...]:
        assert self._image is not None
        return (
            "create",
            "--name",
            name,
            "--pull=never",
            "--init",
            "--no-healthcheck",
            "--network=none",
            "--read-only",
            f"--user={self._container_user}",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--ipc=private",
            "--pids-limit=256",
            "--memory=1g",
            "--shm-size=128m",
            "--tmpfs",
            "/tmp:rw,nosuid,nodev,mode=1777",
            "--mount",
            f"type=bind,src={snapshot},dst={WORKTREE},readonly,bind-recursive=disabled",
            "--mount",
            f"type=bind,src={raw},dst={ARTIFACTS},bind-recursive=disabled",
            "--workdir",
            WORKTREE,
            "--env",
            "HOME=/tmp",
            "--env",
            "TMPDIR=/tmp",
            "--env",
            f"DRY_WORKER_BROWSER_ARTIFACTS={ARTIFACTS}",
            f"--entrypoint={argv[0]}",
            self._image,
            *argv[1:],
        )

    async def _attach(self, name: str, log: Path) -> int:
        with log.open("ab") as stream:
            launch = asyncio.create_task(
                asyncio.create_subprocess_exec(
                    *self._cli,
                    "start",
                    "--attach",
                    name,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=stream,
                    stderr=asyncio.subprocess.STDOUT,
                    cwd=self._root,
                    env=self._env,
                    start_new_session=True,
                )
            )

            async def reap() -> int:
                return await _reap_group(await launch)

            try:
                process = await asyncio.shield(launch)
                return await process.wait()
            finally:
                await _await_cleanup(asyncio.create_task(reap()))

    async def _remove(self, name: str) -> None:
        try:
            result = await self._call("container", "rm", "--force", "--volumes", name)
        except (OSError, TimeoutError) as exc:
            raise DockerCleanupError(
                f"Could not confirm removal of {name}: {exc}"
            ) from exc
        if result.returncode and b"No such container" not in result.stderr:
            raise DockerCleanupError(
                f"Docker cleanup failed for {name}: {result.stderr[-2048:].decode(errors='replace')}"
            )

    async def run(
        self, name: str, snapshot: Path, raw: Path, argv: tuple[str, ...], log: Path
    ) -> int:
        # Keep creation alive until Docker replies. A cancelled client could leave a
        # successfully created container whose ID it never received.
        create = asyncio.create_task(
            self._checked("create", *self._create_args(name, snapshot, raw, argv))
        )

        async def cleanup() -> None:
            try:
                await create
            except Exception:
                # The original create error belongs to the attempt. Check the
                # name even if Docker returned no usable create response.
                pass
            finally:
                await self._remove(name)

        try:
            await asyncio.shield(create)
            client_exit = await self._attach(name, log)
            state = await self._checked(
                "exit inspection",
                "container",
                "inspect",
                "--format",
                "{{json .State}}",
                name,
            )
            observed = json.loads(state)
            if (
                observed["Status"] != "exited"
                or observed["Error"]
                or client_exit != observed["ExitCode"]
            ):
                raise DockerError(
                    f"Container did not return a test exit status (Docker CLI exit {client_exit})"
                )
            return observed["ExitCode"]
        finally:
            await _await_cleanup(asyncio.create_task(cleanup()))
