"""One host-owned browser test channel and its attempt lifecycle."""

import asyncio
import json
import os
import re
import shutil
import stat
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from uuid import uuid4

from drydock_agents.core import profiles
from drydock_agents.core.browser import retention
from drydock_agents.core.browser.files import (
    READ_FILE,
    artifact_paths,
    check_disjoint,
    mount_identity,
    open_directory,
)
from drydock_agents.core.browser.host import (
    BrowserCleanupError,
    resolve_executable,
    run_test,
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


def _reply_summary(log: Path) -> bytes:
    truncated = b"[output truncated]\n"
    with log.open("rb") as stream:
        size = stream.seek(0, os.SEEK_END)
        if size > REPLY_LIMIT:
            stream.seek(size - REPLY_LIMIT + len(truncated))
            return truncated + stream.read(REPLY_LIMIT - len(truncated))
        stream.seek(0)
        tail = stream.read(REPLY_LIMIT)
    return tail


def _remove_channel(channel: Path) -> None:
    shutil.rmtree(channel)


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
        self._round_id = uuid4().hex
        self._name = retention.round_dir_name(self._round_id)
        self._attempts: list[BrowserTestAttempt] = []
        self._attempt_confirmed: dict[int, bool] = {}
        self._inbox: int | None = None
        self._channel: Path | None = None
        self._browser_root: Path | None = None
        self._retention: retention.RoundHandle | None = None
        self._broker: asyncio.Task[None] | None = None
        self._active: asyncio.Task[None] | None = None
        self._active_attempt: BrowserTestAttempt | None = None
        self._stop_status: BrowserAttemptStatus = "cancelled"
        self._binding: BrowserBinding | None = None
        self.cleanup_error: str | None = None
        self._entered = False
        self._prepared = False
        self._closing = False

    @property
    def binding(self) -> BrowserBinding:
        if self._binding is None:
            raise RuntimeError("Browser round has no active channel")
        return self._binding

    @property
    def browser_root(self) -> Path:
        if self._browser_root is None:
            raise RuntimeError("Browser round has no verified browser root")
        return self._browser_root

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
            self._prepare()
        except (OSError, ValueError) as exc:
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

    def _prepare(self) -> None:
        self._worktree = self._worktree.resolve(strict=True)
        project = open_directory(self._worktree)
        os.close(project)
        self._executable = resolve_executable(self._argv[0], self._worktree)
        excluded = (
            self._worktree,
            *(path.resolve() for path in self._caller_roots),
            *_temporary_roots(),
        )
        account = profiles.profile_root()
        root = account / "browser"
        resolved = root.resolve()
        check_disjoint(resolved, excluded)
        check_disjoint(root.absolute(), excluded)
        if any(character in str(resolved) for character in "\r\n"):
            raise ValueError(
                "Browser storage path must fit on one launcher command line"
            )
        str(resolved).encode("utf-8")
        profiles.private_directory(account, create=True)
        profiles.private_directory(root, create=True)
        root = resolved

        results = root / retention.RESULTS_DIR_NAME
        profiles.private_directory(results, create=True)
        self._results = results / self._name
        try:
            with (
                retention.closing_fd(retention.open_browser_root(root)) as root_fd,
                retention.closing_fd(
                    retention.open_private_dir(
                        root_fd, retention.RESULTS_DIR_NAME, create=False
                    )
                ) as results_fd,
            ):
                self._retention = retention.publish_round(results_fd, self._round_id)
        except OSError:
            # The marker may already have been replaced before fsync failed.
            # Leave that UUID alone once its publication lock has unwound.
            self._round_id = uuid4().hex
            self._name = retention.round_dir_name(self._round_id)
            self._results = results / self._name
            self._results.mkdir(mode=0o700)

        channel = root / retention.channel_dir_name(self._round_id)
        channel.mkdir(mode=0o700)
        self._channel = channel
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
        self._browser_root = root
        self._prepared = True
        self._broker = asyncio.create_task(self._serve())

    def _make_attempt_recorder(
        self, number: int
    ) -> Callable[[retention.ProcessState], None]:
        def record(state: retention.ProcessState) -> None:
            handle = self._retention
            if handle is None:
                return
            try:
                handle.write_attempt_state(number, state)
            except OSError:
                return
            if state.state == "stopped":
                self._attempt_confirmed[number] = True

        return record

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
                durable = self._results / retention.attempt_dir_name(number)
                durable.mkdir(mode=0o700)
                self._attempt_confirmed[number] = False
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
        reply_code = 125
        artifacts = log.parent / "artifacts"
        try:
            artifacts.mkdir(mode=0o700)
            code = await run_test(
                self._executable,
                self._argv,
                self._worktree,
                log,
                artifacts,
                record_state=self._make_attempt_recorder(attempt.number),
            )
            if code < 0:
                code = 128 - code
            attempt.exit_code = code
            attempt.artifacts = await asyncio.to_thread(artifact_paths, artifacts)
            attempt.status = "passed" if code == 0 else "failed"
            reply_code = code
        except asyncio.CancelledError:
            attempt.status = self._stop_status
            reply_code = 124 if attempt.status == "timed_out" else 125
            raise
        except (OSError, ValueError) as exc:
            if self._closing:
                attempt.status = self._stop_status
            with log.open("ab") as stream:
                stream.write(
                    f"\nBrowser runner: {exc}\n".encode(
                        "utf-8", errors="backslashreplace"
                    )
                )
            if isinstance(exc, BrowserCleanupError):
                raise
        finally:
            self._publish(request_id, reply_code, _reply_summary(log))

    async def _close_shielded(self, status: BrowserAttemptStatus) -> None:
        async def close() -> None:
            try:
                await self._close(status)
            except (OSError, ValueError) as exc:
                self.cleanup_error = str(exc) or type(exc).__name__

        await _await_cleanup(asyncio.create_task(close()))

    async def _close(self, status: BrowserAttemptStatus) -> None:
        channel_error: Exception | None = None
        attempt_error: Exception | None = None
        channel_cleaned = True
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
            except (OSError, ValueError) as exc:
                channel_error = exc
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
                    if isinstance(outcome, Exception) and attempt_error is None:
                        attempt_error = outcome
        finally:
            self._binding = None
            if self._inbox is not None:
                inbox_fd = self._inbox
                self._inbox = None
                os.close(inbox_fd)
            if self._channel is not None:
                channel = self._channel
                self._channel = None
                try:
                    _remove_channel(channel)
                except OSError as exc:
                    channel_cleaned = False
                    if channel_error is None:
                        channel_error = exc
            handle = self._retention
            self._retention = None
            if handle is not None:
                try:
                    if (
                        self._prepared
                        and channel_cleaned
                        and channel_error is None
                        and attempt_error is None
                        and all(self._attempt_confirmed.values())
                    ):
                        try:
                            handle.mark_finished()
                        except OSError, ValueError:
                            pass
                finally:
                    handle.release()
        if attempt_error is not None:
            raise attempt_error
        if channel_error is not None:
            raise channel_error

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        timed_out = exc_type is TimeoutError or (
            self._deadline is not None
            and asyncio.get_running_loop().time() >= self._deadline
        )
        await self._close_shielded("timed_out" if timed_out else "cancelled")
