"""One host-owned browser test channel and its attempt lifecycle."""

import asyncio
import json
import os
import re
import stat
import tempfile
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from uuid import uuid4

from drydock_agents.core import profiles
from drydock_agents.core.browser.docker import (
    DockerCleanupError,
    DockerDriver,
    DockerError,
)
from drydock_agents.core.browser.files import (
    READ_FILE,
    check_disjoint,
    copy_tree,
    mount_identity,
    open_directory,
    protected_name,
)
from drydock_agents.core.errors import WorkerError, diagnostic
from drydock_agents.core.execution import _await_cleanup
from drydock_agents.core.schemas import (
    BrowserAttemptStatus,
    BrowserTestAttempt,
    BrowserTestResult,
    WorkspaceAccess,
)

REQUEST_LIMIT = 512
REPLY_LIMIT = 8192
REQUEST_FILE = re.compile(r"(?P<id>[a-zA-Z0-9]{16,64})\.json")
POLL_INTERVAL = 0.05


@dataclass(frozen=True)
class BrowserBinding:
    launcher: Path
    inbox: Path
    replies: Path


def _worktree(path: Path, home: Path) -> Path:
    root = path.resolve(strict=True)
    reserved = (
        "/bin",
        "/sbin",
        "/usr",
        "/etc",
        "/dev",
        "/proc",
        "/sys",
        "/run",
        "/System",
        "/Library",
        "/private/var/db",
        "/private/var/run",
    )
    system = [Path(item).resolve() for item in reserved]
    if (
        home.is_relative_to(root)
        or any(protected_name(part) for part in root.parts)
        or any(
            root.is_relative_to(path) or path.is_relative_to(root) for path in system
        )
    ):
        raise ValueError(
            "Browser testing requires a project worktree outside host system and profile paths"
        )
    return root


def _temporary_roots() -> tuple[Path, ...]:
    paths = ["/tmp", "/var/tmp", "/dev/shm", tempfile.gettempdir()]
    paths.extend(os.environ.get(name, "") for name in ("TMPDIR", "TEMP", "TMP"))
    if "CS_DARWIN_USER_TEMP_DIR" in os.confstr_names:
        paths.append(os.confstr("CS_DARWIN_USER_TEMP_DIR") or "")
    return tuple(Path(path).resolve() for path in paths if Path(path).is_absolute())


def _valid_request(inbox: int, name: str, request_id: str) -> bool:
    try:
        fd = os.open(name, READ_FILE, dir_fd=inbox)
        with os.fdopen(fd, "rb") as request:
            info = os.fstat(fd)
            if not (
                stat.S_ISREG(info.st_mode)
                and info.st_nlink == 1
                and info.st_size <= REQUEST_LIMIT
                and mount_identity(fd) == mount_identity(inbox)
            ):
                return False
            data = request.read(REQUEST_LIMIT + 1)
        if len(data) > REQUEST_LIMIT:
            return False
        items = json.loads(data.decode("utf-8"), object_pairs_hook=tuple)
        if not isinstance(items, tuple) or len(items) != 2:
            return False
        request = dict(items)
        return (
            request.keys() == {"version", "id"}
            and type(request["version"]) is int
            and request["version"] == 1
            and request["id"] == request_id
        )
    except OSError, ValueError, RecursionError:
        return False


def _make_scratch(root: Path) -> tuple[Path, Path]:
    snapshot, raw = root / "project", root / "output"
    snapshot.mkdir(mode=0o755)
    snapshot.chmod(0o755)
    raw.mkdir()
    # This controlled bind is the only durable write destination in the container.
    raw.chmod(0o777)
    return snapshot, raw


def _reply_summary(log: Path) -> bytes:
    with log.open("rb") as stream:
        size = stream.seek(0, os.SEEK_END)
        stream.seek(max(0, size - REPLY_LIMIT))
        tail = stream.read(REPLY_LIMIT)
    return (b"[output truncated]\n" + tail) if size > REPLY_LIMIT else tail


class BrowserRound:
    def __init__(
        self,
        access: WorkspaceAccess,
        *,
        private_workspace: Path,
        writable_roots: tuple[Path, ...] = (),
        deadline: float | None = None,
    ):
        if not access.test_argv:
            raise ValueError("Browser testing requires a test command")
        self._argv = tuple(access.test_argv)
        self._worktree = Path(access.worktree)
        self._caller_roots = (
            private_workspace,
            *writable_roots,
            *(
                Path(path)
                for path in [access.temp_dir, *access.runtime_dirs]
                if path is not None
            ),
        )
        self._deadline = deadline
        self._name = f"drydock-browser-{uuid4().hex}"
        self._attempts: list[BrowserTestAttempt] = []
        self._source: int | None = None
        self._inbox: int | None = None
        self._control: tempfile.TemporaryDirectory[str] | None = None
        self._scratch: tempfile.TemporaryDirectory[str] | None = None
        self._broker: asyncio.Task[None] | None = None
        self._active: asyncio.Task[None] | None = None
        self._active_attempt: BrowserTestAttempt | None = None
        self._stop_status: BrowserAttemptStatus = "cancelled"
        self._binding: BrowserBinding | None = None
        self.cleanup_error: str | None = None
        self._entered = False
        self._closing = False

    @property
    def binding(self) -> BrowserBinding:
        if self._binding is None:
            raise RuntimeError("Browser round has no active channel")
        return self._binding

    def result(self) -> BrowserTestResult:
        attempts = self._attempts
        if self._active is not None and not self._active.done():
            attempts = attempts[:-1]
        return BrowserTestResult(
            status=attempts[-1].status if attempts else "not_run",
            attempts=[attempt.model_copy(deep=True) for attempt in attempts],
        )

    async def __aenter__(self) -> "BrowserRound":
        if self._entered:
            raise RuntimeError("A browser round can only be entered once")
        self._entered = True
        try:
            await self._prepare()
        except (DockerError, OSError, ValueError, TimeoutError) as exc:
            await self._close_shielded("cancelled")
            raise WorkerError(
                diagnostic(
                    "browser_runtime_unavailable",
                    field="browser",
                    value=True,
                    layer="browser",
                    detail=str(exc)
                    .encode("utf-8", errors="backslashreplace")
                    .decode("utf-8"),
                )
            ) from exc
        except BaseException:
            await self._close_shielded("cancelled")
            raise
        return self

    async def _prepare(self) -> None:
        image = os.environ.get("DRY_WORKER_BROWSER_IMAGE")
        if not image:
            raise DockerError(
                "DRY_WORKER_BROWSER_IMAGE must name an already-loaded image"
            )
        project = _worktree(self._worktree, profiles.account_home().resolve())
        excluded = (
            project,
            *(path.resolve() for path in self._caller_roots),
            *_temporary_roots(),
        )
        account = profiles.profile_root()
        root = account / "browser"
        resolved = root.resolve()
        check_disjoint(resolved, excluded)
        check_disjoint(root.absolute(), excluded)
        mount_root = str(resolved)
        mount_root.encode("utf-8")
        if any(character in mount_root for character in ',"\r\n'):
            raise ValueError("Browser storage path cannot be encoded as a Docker mount")
        profiles.private_directory(account, create=True)
        profiles.private_directory(root, create=True)
        root = resolved
        self._source = open_directory(project)
        parent = open_directory(project.parent)
        try:
            if mount_identity(self._source) != mount_identity(parent):
                raise ValueError("The project worktree is a separate mount")
        finally:
            os.close(parent)

        self._scratch = tempfile.TemporaryDirectory(prefix="staging-", dir=root)
        self._driver = DockerDriver(Path(self._scratch.name), excluded)
        with tempfile.TemporaryDirectory(
            prefix="preflight-", dir=self._scratch.name
        ) as staging:
            snapshot, raw = _make_scratch(Path(staging))
            await copy_tree(self._source, snapshot)
            await self._driver.prepare(
                image, f"{self._name}-prepare", snapshot, raw, self._argv[0]
            )

        results = root / "results"
        profiles.private_directory(results, create=True)
        self._results = results / self._name
        self._results.mkdir(mode=0o700)
        self._control = tempfile.TemporaryDirectory(prefix="channel-", dir=root)
        channel = Path(self._control.name)
        binding = BrowserBinding(
            channel / "request.sh", channel / "inbox", channel / "replies"
        )
        binding.inbox.mkdir(mode=0o700)
        binding.replies.mkdir(mode=0o700)
        binding.launcher.write_bytes(
            files("drydock_agents.core.browser").joinpath("request.sh").read_bytes()
        )
        binding.launcher.chmod(0o400)
        self._binding = binding
        self._inbox = open_directory(binding.inbox)
        self._broker = asyncio.create_task(self._serve())

    async def _serve(self) -> None:
        inbox = self._inbox
        assert inbox is not None
        while True:
            for name in os.listdir(inbox):
                match = REQUEST_FILE.fullmatch(name)
                if match is None:
                    continue
                request_id = match["id"]
                valid = _valid_request(inbox, name, request_id)
                try:
                    os.unlink(name, dir_fd=inbox)
                except FileNotFoundError, IsADirectoryError:
                    continue
                if (self.binding.replies / request_id).exists():
                    continue
                active = self._active is not None and not self._active.done()
                if (
                    active
                    and self._active is not None
                    and self._active.get_name() == request_id
                ):
                    continue
                if not valid:
                    self._publish(request_id, 64, b"Invalid browser request.\n")
                    continue
                if active:
                    self._publish(request_id, 75, b"Browser runner is busy.\n")
                    continue
                if self._active is not None:
                    self._active.result()
                number = len(self._attempts) + 1
                durable = self._results / f"attempt-{number}"
                durable.mkdir(mode=0o700)
                log = durable / "output.log"
                log.touch(mode=0o600, exist_ok=False)
                attempt = BrowserTestAttempt(
                    number=number, status="error", log_path=str(log)
                )
                self._attempts.append(attempt)
                self._active_attempt = attempt
                self._active = asyncio.create_task(
                    self._attempt(request_id, attempt, log), name=request_id
                )
            await asyncio.sleep(POLL_INTERVAL)

    def _publish(self, request_id: str, code: int, summary: bytes) -> None:
        replies = self.binding.replies
        pending = replies / f".{request_id}"
        with pending.open("xb") as reply:
            reply.write(f"{code}\n".encode() + summary)
        pending.chmod(0o400)
        pending.replace(replies / request_id)

    async def _attempt(
        self, request_id: str, attempt: BrowserTestAttempt, log: Path
    ) -> None:
        assert self._source is not None and self._scratch is not None
        reply_code = 125
        try:
            with tempfile.TemporaryDirectory(
                prefix="attempt-", dir=self._scratch.name
            ) as staging:
                snapshot, raw = _make_scratch(Path(staging))
                await copy_tree(self._source, snapshot)
                code = await self._driver.run(
                    f"{self._name}-{attempt.number}", snapshot, raw, self._argv, log
                )
                attempt.exit_code = code
                saved = log.parent / "artifacts"
                saved.mkdir(mode=0o700)
                source = open_directory(raw)
                try:
                    attempt.artifacts = [
                        str(path)
                        for path in await copy_tree(source, saved, artifacts=True)
                    ]
                finally:
                    os.close(source)
            attempt.status = "passed" if code == 0 else "failed"
            reply_code = code
        except asyncio.CancelledError:
            attempt.status = self._stop_status
            reply_code = 124 if attempt.status == "timed_out" else 125
            raise
        except (DockerError, OSError, ValueError, TimeoutError) as exc:
            if self._closing:
                attempt.status = self._stop_status
            with log.open("ab") as stream:
                stream.write(
                    f"\nBrowser runner: {exc}\n".encode(
                        "utf-8", errors="backslashreplace"
                    )
                )
            if isinstance(exc, DockerCleanupError):
                raise
        finally:
            self._publish(request_id, reply_code, _reply_summary(log))

    async def _close_shielded(self, status: BrowserAttemptStatus) -> None:
        async def close() -> None:
            try:
                await self._close(status)
            except (DockerError, OSError, ValueError, TimeoutError) as exc:
                self.cleanup_error = str(exc) or type(exc).__name__

        await _await_cleanup(asyncio.create_task(close()))

    async def _close(self, status: BrowserAttemptStatus) -> None:
        try:
            self._closing = True
            if self._broker is not None:
                self._broker.cancel()
            try:
                if self._binding is not None:
                    self._binding.launcher.unlink(missing_ok=True)
                    self._binding.inbox.rename(
                        self._binding.inbox.with_name("closed-inbox")
                    )
            finally:
                self._stop_status = status
                if self._active is not None:
                    self._active.cancel()
                settled = await asyncio.gather(
                    *(
                        task
                        for task in (self._broker, self._active)
                        if task is not None
                    ),
                    return_exceptions=True,
                )
                if self._active is not None and self._active.cancelled():
                    assert self._active_attempt is not None
                    self._active_attempt.status = status
                for outcome in settled:
                    if isinstance(outcome, Exception):
                        raise outcome
        finally:
            self._binding = None
            for fd in (self._inbox, self._source):
                if fd is not None:
                    os.close(fd)
            for directory in (self._control, self._scratch):
                if directory is not None:
                    directory.cleanup()

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        timed_out = exc_type is TimeoutError or (
            self._deadline is not None
            and asyncio.get_running_loop().time() >= self._deadline
        )
        await self._close_shielded("timed_out" if timed_out else "cancelled")
