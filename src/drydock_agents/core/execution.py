import asyncio
import os
import signal
from collections.abc import Awaitable, Callable
from dataclasses import replace
from tempfile import NamedTemporaryFile

from anyio import CancelScope

from drydock_agents.core.adapter import Command, Output

TERMINATION_GRACE = 3


def _signal_group(group: int, sig: int) -> bool:
    try:
        os.killpg(group, sig)
    except ProcessLookupError:
        return False
    return True


async def _reap_group(process: asyncio.subprocess.Process) -> int:
    async def signal_group(sig: int) -> bool:
        try:
            return _signal_group(process.pid, sig)
        except PermissionError as exc:
            # macOS can revoke sandbox group access before asyncio observes
            # the leader's exit. Wait briefly for that observation; a group
            # that remains alive must still report the permission failure.
            try:
                async with asyncio.timeout(TERMINATION_GRACE):
                    while process.returncode is None:
                        await asyncio.sleep(0.01)
            except TimeoutError:
                raise exc
            return False

    if await signal_group(signal.SIGTERM):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + TERMINATION_GRACE
        while await signal_group(0):
            remaining = deadline - loop.time()
            if remaining <= 0:
                await signal_group(signal.SIGKILL)
                break
            await asyncio.sleep(min(0.05, remaining))
    return await process.wait()


async def _await_cleanup[T](cleanup: asyncio.Task[T]) -> T:
    # A timeout and a host shutdown may both cancel the same dispatch.
    cancelled = False
    with CancelScope(shield=True):
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                cancelled = True
    result = cleanup.result()
    if cancelled:
        raise asyncio.CancelledError
    return result


async def _reap_and_capture(
    process: asyncio.subprocess.Process,
    io: asyncio.Task[tuple[bytes, bytes]],
    on_exit: Callable[[Output], None] | None,
) -> Output:
    returncode = await _reap_group(process)
    stdout = stderr = b""
    try:
        stdout, stderr = await io
    finally:
        output = Output(stdout, stderr, returncode)
        if on_exit is not None:
            on_exit(output)
    return output


async def _exchange(
    process: asyncio.subprocess.Process,
    payload: bytes,
    accept_input: Callable[[bytes], bool] | None,
    exchange_input: Callable[
        [asyncio.StreamReader, asyncio.StreamWriter], Awaitable[bytes]
    ]
    | None = None,
) -> tuple[bytes, bytes]:
    if exchange_input is not None:
        stdin, stdout_reader, stderr_reader = (
            process.stdin,
            process.stdout,
            process.stderr,
        )
        assert stdin and stdout_reader and stderr_reader

        async def exchange() -> bytes:
            try:
                reply = await exchange_input(stdout_reader, stdin)
            finally:
                stdin.close()
            await stdout_reader.read()
            return reply

        output, errors = await asyncio.gather(exchange(), stderr_reader.read())
        return output, errors
    if accept_input is None:
        return await process.communicate(payload)

    assert process.stdin and process.stdout and process.stderr

    async def exchange_stdout() -> bytes:
        assert process.stdin and process.stdout
        prefix = bytearray()
        try:
            while chunk := await process.stdout.read(64 * 1024):
                line, newline, rest = chunk.partition(b"\n")
                prefix.extend(line)
                if newline:
                    accepted = accept_input(bytes(prefix))
                    prefix.extend(newline + rest)
                    if accepted:
                        process.stdin.write(payload)
                        await process.stdin.drain()
                    break
        except BrokenPipeError, ConnectionResetError:
            pass
        finally:
            process.stdin.close()
        return bytes(prefix) + await process.stdout.read()

    stdout, stderr = await asyncio.gather(exchange_stdout(), process.stderr.read())
    return stdout, stderr


async def run_process(
    command: Command,
    stdin: str = "",
    *,
    on_exit: Callable[[Output], None] | None = None,
) -> Output:
    if command.session_file is not None:
        flag, content = command.session_file
        with NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".json") as file:
            file.write(content)
            file.flush()
            index = command.session_file_index
            if index is None:
                index = len(command.argv)
            prepared = replace(
                command,
                argv=(*command.argv[:index], flag, file.name, *command.argv[index:]),
                session_file=None,
            )
            return await _run_process(prepared, stdin, on_exit)
    return await _run_process(command, stdin, on_exit)


async def _run_process(
    command: Command,
    stdin: str,
    on_exit: Callable[[Output], None] | None,
) -> Output:
    payload = (command.encode_input(stdin) if command.encode_input else stdin).encode(
        "utf-8"
    )
    launch = asyncio.create_task(
        asyncio.create_subprocess_exec(
            *command.argv,
            cwd=command.cwd,
            env=command_environment(command),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            # Some headless harnesses also try /dev/tty when stdin is piped.
            start_new_session=True,
        )
    )
    try:
        process = await asyncio.shield(launch)
    except asyncio.CancelledError:

        async def reap_late_launch() -> None:
            # The fork may already have happened while its transport is still opening.
            try:
                process = await launch
            except OSError:
                return
            io = asyncio.create_task(process.communicate(b""))
            await _reap_and_capture(process, io, on_exit)

        await _await_cleanup(asyncio.create_task(reap_late_launch()))
        raise

    io = asyncio.create_task(
        _exchange(process, payload, command.accept_input, command.exchange_input)
    )
    try:
        # The reaper below owns the I/O result, including EOF during cancellation.
        # wait() leaves io running without shield() logging its exception a second time.
        await asyncio.wait({io})
    finally:
        output = await _await_cleanup(
            asyncio.create_task(_reap_and_capture(process, io, on_exit))
        )
    return output


def command_environment(command: Command) -> dict[str, str] | None:
    if not command.env_overrides and not command.env_remove:
        return None
    return {
        key: os.environ[key] for key in os.environ if key not in command.env_remove
    } | (command.env_overrides or {})
