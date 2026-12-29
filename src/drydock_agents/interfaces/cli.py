import asyncio
import json
import os
import signal
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from enum import StrEnum
from importlib.metadata import version
from types import FrameType
from typing import Annotated

import typer
from pydantic import ValidationError
from rich.console import Console
from rich.table import Table
from typer._click import Context
from typer._click.exceptions import NoArgsIsHelpError, UsageError
from typer.core import TyperCommand

from drydock_agents.adapters import BACKENDS, CLEANERS
from drydock_agents.core.cleanup import (
    CleanupReport,
    Window,
    parse_window,
    run_cleanup,
    select_backends,
)
from drydock_agents.core.cleanup import Status as CleanupStatus
from drydock_agents.core.discovery import Discovery
from drydock_agents.core.errors import (
    Diagnostic,
    WorkerError,
    diagnostic,
    validation_error,
)
from drydock_agents.core.initialization import initialize_backend, signed_in
from drydock_agents.core.issue_logs import (
    ReportError,
    ReportReceipt,
    add_report_update,
    create_report,
)
from drydock_agents.core.profile_lock import AccountProfiles
from drydock_agents.core.runner import Runner
from drydock_agents.core.schemas import (
    TIMEOUT_SECONDS,
    ResumeRequest,
    StartRequest,
    Status,
    TaskResult,
    WorkerRequest,
)
from drydock_agents.core.settings import (
    BACKENDS_ENV,
    Settings,
    guard_recursion,
    load_backend_defaults,
    load_enabled_backends,
    update_enabled_backends,
)
from drydock_agents.interfaces.cleanup_display import CleanupDisplay
from drydock_agents.interfaces.worker_display import backend_progress

app = typer.Typer(
    help="Dispatch a dry-mode worker in a private workspace and read its response.",
    no_args_is_help=True,
)
report_issue_app = typer.Typer(
    help="Create or append to a local Drydock bug report from stdin JSON.",
    no_args_is_help=False,
)
app.add_typer(report_issue_app, name="report-issue")
out = Console(highlight=False, markup=False, soft_wrap=True)
err = Console(stderr=True, highlight=False, markup=False)


def _show_version(requested: bool) -> None:
    if requested:
        print(f"dry-worker {version('drydock-agents')}")
        raise typer.Exit


@app.callback()
def options(
    _version: bool = typer.Option(
        False,
        "--version",
        callback=_show_version,
        is_eager=True,
        help="Show the installed Drydock version and exit.",
    ),
) -> None:
    pass


async def _check_logins(selected: tuple[str, ...]) -> int:
    discovery = Discovery(BACKENDS)
    code = 0
    for backend in selected:
        try:
            state = await signed_in(discovery, backend)
        except WorkerError as exc:
            out.print(f"{backend}: could not check")
            _print_diagnostic(exc.error)
            state = None
        else:
            out.print(
                f"{backend}: "
                + {
                    True: "signed in",
                    False: "not signed in. Run dry-worker init and choose login.",
                    None: "could not check. Its native status command gave no clear answer.",
                }[state]
            )
        if not state:
            code = 1
    return code


def _runner(host: str) -> Runner:
    guard_recursion()
    return Runner(Settings.load(), BACKENDS, host)


def _json(data: dict | list) -> None:
    print(json.dumps(data, ensure_ascii=False))


def _command(operation: Callable[[], int], as_json: bool) -> None:
    try:
        code = operation()
    except ValidationError as exc:
        code = _report_failure(validation_error(exc), as_json)
    except WorkerError as exc:
        code = _report_failure(exc, as_json)
    if code:
        raise typer.Exit(code)


def _print_diagnostic(issue: Diagnostic) -> None:
    err.print(f"{issue.severity} [{issue.code}] {issue.message}")
    if issue.detail:
        err.print(issue.detail)
    err.print(issue.remedy)


def _report_failure(exc: WorkerError, as_json: bool) -> int:
    if as_json:
        _json({"error": exc.error.model_dump(mode="json", exclude_none=True)})
    _print_diagnostic(exc.error)
    return 2


def _result(result: TaskResult, as_json: bool) -> None:
    output = result.result()
    if as_json:
        _json(output.model_dump(mode="json"))
    elif output.response is not None:
        answer = output.response.answer
        sys.stdout.write(answer)
        if not answer.endswith("\n"):
            sys.stdout.write("\n")
    else:
        out.print(output.status)
    if not as_json and (browser_test := output.browser_test) is not None:
        err.print(
            f"Browser test: {browser_test.status} ({len(browser_test.attempts)} attempts)"
        )
    if output.error:
        _print_diagnostic(output.error)
        if not as_json and output.error.raw_output is not None:
            sys.stderr.write(output.error.raw_output)
            if not output.error.raw_output.endswith("\n"):
                sys.stderr.write("\n")
    for warning in output.warnings:
        _print_diagnostic(warning)


@app.command()
def init(
    check: bool = typer.Option(
        False,
        "--check",
        help="Only report whether each enabled worker is signed in.",
    ),
    only: str | None = typer.Option(
        None,
        "--backend",
        help="With --check, check only codex, claude, or agy, even if disabled.",
    ),
) -> None:
    """Choose enabled backends and set up their native worker profiles."""

    def operation() -> int:
        guard_recursion()
        if check:
            supported = [
                name for name, entry in BACKENDS.items() if entry.adapter is not None
            ]
            return asyncio.run(_check_logins(select_backends(only, supported, "init")))
        if only is not None:
            raise WorkerError(
                diagnostic(
                    "invalid_cli_usage",
                    reason="--backend needs --check.",
                    command="dry-worker init",
                )
            )
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise WorkerError(diagnostic("init_requires_terminal"))
        from drydock_agents.interfaces.init_ui import (
            choose_action,
            choose_workers,
            edit_defaults,
            worker_summary,
        )

        supported = {
            name for name, entry in BACKENDS.items() if entry.adapter is not None
        }
        current = load_enabled_backends(supported, override=None)
        if current is not None:
            out.print(worker_summary("Enabled on disk: ", current))
        if (override := os.environ.get(BACKENDS_ENV)) is not None:
            out.print(
                f"DRY_WORKER_BACKENDS override for this process: {override or '(none)'}"
            )

        action = "Set up workers"
        if current is not None:
            action = choose_action()
            if action == "Done":
                return 0

        disable = action == "Disable workers"
        discovery = Discovery(BACKENDS)
        if disable:
            choices = [(name, None) for name in (current or ())]
            prompt = "Select workers to disable"
        else:
            discovered = asyncio.run(discovery.list_backends())
            missing = [
                info.backend
                for info in discovered
                if info.backend in (current or ()) and not info.installed
            ]
            if missing:
                out.print(
                    worker_summary("Enabled on disk but missing from PATH: ", missing)
                )
            choices = [
                (info.backend, info.version) for info in discovered if info.available
            ]
            prompt = (
                "Select workers to enable"
                if current is None
                else "Select workers to set up"
            )
        if not choices:
            out.print(
                "No enabled workers to disable."
                if disable
                else "No supported workers found on PATH."
            )
            return 0
        selected = choose_workers(prompt, choices, show_versions=not disable)
        if not selected:
            return 0

        def confirm_login(backend: str) -> bool:
            while True:
                action = (
                    typer.prompt(
                        f"Native sign-in for {backend} (login/skip/cancel)",
                        default="skip",
                    )
                    .strip()
                    .lower()
                )
                if action in {"login", "skip", "cancel"}:
                    break
                out.print("Enter login, skip, or cancel.")
            if action == "cancel":
                raise typer.Abort()
            if action == "skip":
                out.print(
                    f"Skipped native sign-in for {backend}. Its profile can be set up separately."
                )
                return False
            return True

        edits = {}
        if not disable:
            edits = edit_defaults(
                {backend: load_backend_defaults(backend) for backend in selected}
            )
            for backend in selected:
                initialize_backend(discovery, backend, confirm_login)
        if path := update_enabled_backends(
            supported, selected, disable=disable, defaults_edits=edits
        ):
            out.print(f"Saved enabled backends and worker preferences to {path}.")
        if not disable:
            out.print(worker_summary("Processed workers: ", selected))
        return 0

    _command(operation, False)


@app.command()
def backends(
    as_json: bool = typer.Option(False, "--json", help="Write machine-readable JSON."),
) -> None:
    """Report harness versions, dispatch availability, and feature compatibility."""

    def operation() -> int:
        runner = _runner("cli")
        results = asyncio.run(runner.discovery.list_backends())
        if as_json:
            _json([result.model_dump(mode="json") for result in results])
        else:
            table = Table(
                "Backend",
                "Executable",
                "Version",
                "Enabled",
                "Status",
                "Workspace access",
                "Browser",
            )
            for result in results:
                status = (
                    "available"
                    if result.available
                    else f"{result.reason}. {result.remedy}"
                )
                version = (result.version or "unknown") if result.installed else "—"
                table.add_row(
                    result.backend,
                    result.executable,
                    version,
                    "yes" if result.enabled else "no",
                    status,
                    "yes" if result.feature_support.get("workspace_access") else "no",
                    "yes" if result.feature_support.get("browser") else "no",
                )
            out.print(table)
        return 0

    _command(operation, as_json)


class InputFormat(StrEnum):
    TEXT = "text"
    JSON = "json"


WorktreeOption = Annotated[
    str | None, typer.Option(help="Absolute checkout directory for this round.")
]
TempDirOption = Annotated[
    str | None, typer.Option(help="Absolute temporary directory for this round.")
]
RuntimeDirOption = Annotated[
    list[str] | None, typer.Option(help="Absolute runtime directory. Repeat as needed.")
]
TestArgvOption = Annotated[
    str | None, typer.Option(help="JSON array for one test command and its arguments.")
]
BrowserOption = Annotated[
    bool,
    typer.Option(
        "--browser",
        help="Run the fixed browser test argv in the worktree with the runner's host permissions.",
    ),
]
ProgressOption = Annotated[
    bool,
    typer.Option("--progress", help="Write backend progress to stderr with --json."),
]


@app.command()
def start(
    backend: str = typer.Option(..., help="Worker backend from dry-worker backends."),
    model: str | None = typer.Option(
        None, help="Override the local harness model for this run."
    ),
    effort: str | None = typer.Option(
        None, help="Override the local harness effort for this run."
    ),
    web: bool = typer.Option(
        False,
        "--web",
        help="Allow WebFetch, WebSearch, and Bash curl/wget for this run under native policy.",
    ),
    timeout_s: int = typer.Option(
        TIMEOUT_SECONDS,
        "--timeout-s",
        help="Round timeout in seconds, in 300 s steps from 900.",
    ),
    as_json: bool = typer.Option(False, "--json", help="Write machine-readable JSON."),
    input_format: InputFormat = typer.Option(
        InputFormat.TEXT, help="Read task text or a JSON WorkerRequest from stdin."
    ),
    worktree: WorktreeOption = None,
    temp_dir: TempDirOption = None,
    runtime_dir: RuntimeDirOption = None,
    test_argv_json: TestArgvOption = None,
    browser: BrowserOption = False,
    progress: ProgressOption = False,
) -> None:
    """Read a task from stdin and wait for the first worker response."""

    _run_round(
        StartRequest,
        as_json,
        input_format,
        backend=backend,
        model=model,
        effort=effort,
        web=web,
        timeout_s=timeout_s,
        worktree=worktree,
        temp_dir=temp_dir,
        runtime_dir=runtime_dir,
        test_argv_json=test_argv_json,
        browser=browser,
        progress=progress,
    )


@app.command()
def resume(
    backend: str = typer.Option(..., help="Backend from the previous result."),
    session_id: str = typer.Option(..., "--session-id", help="Native session UUID."),
    workspace: str = typer.Option(
        ..., help="Absolute workspace path from the previous result."
    ),
    model: str | None = typer.Option(None, help="Override the model for this round."),
    effort: str | None = typer.Option(None, help="Override the effort for this round."),
    web: bool = typer.Option(False, "--web", help="Request web access for this round."),
    timeout_s: int = typer.Option(
        TIMEOUT_SECONDS, "--timeout-s", help="Round timeout in seconds."
    ),
    as_json: bool = typer.Option(False, "--json", help="Write machine-readable JSON."),
    input_format: InputFormat = typer.Option(
        InputFormat.TEXT, help="Read task text or a JSON WorkerRequest from stdin."
    ),
    worktree: WorktreeOption = None,
    temp_dir: TempDirOption = None,
    runtime_dir: RuntimeDirOption = None,
    test_argv_json: TestArgvOption = None,
    browser: BrowserOption = False,
    progress: ProgressOption = False,
) -> None:
    """Send a follow-up from stdin to the original native session and workspace."""
    _run_round(
        ResumeRequest,
        as_json,
        input_format,
        backend=backend,
        session_id=session_id,
        workspace=workspace,
        model=model,
        effort=effort,
        web=web,
        timeout_s=timeout_s,
        worktree=worktree,
        temp_dir=temp_dir,
        runtime_dir=runtime_dir,
        test_argv_json=test_argv_json,
        browser=browser,
        progress=progress,
    )


def _run_round(
    request_type: type[StartRequest],
    as_json: bool,
    input_format: InputFormat,
    *,
    backend: str,
    worktree: str | None,
    temp_dir: str | None,
    runtime_dir: list[str] | None,
    test_argv_json: str | None,
    browser: bool,
    progress: bool,
    **options: object,
) -> None:
    async def report_backend(backend: str) -> None:
        line = f"{backend_progress(backend)}\n".encode(
            sys.stderr.encoding or "utf-8",
            errors=sys.stderr.errors or "backslashreplace",
        )
        # Bypass buffering so a closed pipe cannot cause exit 120 at shutdown.
        os.write(sys.stderr.fileno(), line)

    async def dispatch(runner: Runner, request: StartRequest) -> TaskResult:
        loop = asyncio.get_running_loop()
        dispatch_task = asyncio.current_task()
        assert dispatch_task is not None
        terminated = False

        def on_terminate() -> None:
            nonlocal terminated
            terminated = True
            dispatch_task.cancel()

        loop.add_signal_handler(signal.SIGTERM, on_terminate)
        try:
            try:
                return await runner.run(
                    request,
                    on_backend_selected=report_backend
                    if progress or not as_json
                    else None,
                )
            finally:
                await runner.stop_retention()
        except asyncio.CancelledError:
            if terminated:
                raise typer.Exit(128 + signal.SIGTERM) from None
            raise
        finally:
            loop.remove_signal_handler(signal.SIGTERM)

    def operation() -> int:
        runner = _runner("cli")
        runner.discovery.resolve(backend)
        try:
            task = sys.stdin.buffer.read().decode("utf-8")
        except UnicodeDecodeError as exc:
            raise WorkerError(
                diagnostic(
                    "invalid_input", reason="task input must be UTF-8", field="task"
                )
            ) from exc
        worker = (
            WorkerRequest.model_validate_json(task)
            if input_format == InputFormat.JSON
            else WorkerRequest(task=task)
        )
        access = {
            field: value
            for field, value in (
                ("worktree", worktree),
                ("temp_dir", temp_dir),
                ("runtime_dirs", runtime_dir),
            )
            if value is not None
        }
        if test_argv_json is not None:
            try:
                test_argv = json.loads(test_argv_json)
            except ValueError as exc:
                raise WorkerError(
                    diagnostic(
                        "invalid_input",
                        field="workspace_access.test_argv",
                        reason="expected a JSON array of command arguments",
                    )
                ) from exc
            access["test_argv"] = test_argv
        request = request_type.model_validate(
            {
                **worker.model_dump(),
                "backend": backend,
                "browser": browser,
                **options,
                "workspace_access": access or None,
            }
        )
        result = asyncio.run(dispatch(runner, request))
        _result(result, as_json)
        return 0 if result.status == Status.COMPLETED else 1

    _command(operation, as_json)


def _reject_json_constant(token: str) -> None:
    raise ValueError(f"Invalid JSON constant: {token}")


def _read_report_json() -> object:
    try:
        raw_text = sys.stdin.buffer.read().decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ReportError(
            "invalid_report_input",
            "Report input on stdin must be valid UTF-8.",
        ) from exc
    try:
        return json.loads(raw_text, parse_constant=_reject_json_constant)
    except (ValueError, RecursionError) as exc:
        raise ReportError(
            "invalid_report_input",
            "Report input on stdin must be valid JSON.",
        ) from exc


def _run_report_command(operation: Callable[[object], ReportReceipt]) -> None:
    try:
        payload = _read_report_json()
        receipt = operation(payload)
    except ReportError as exc:
        _json(exc.payload())
        err.print(f"error [{exc.code}] {exc.message}")
        raise typer.Exit(exc.exit_code) from None
    _json(receipt.model_dump(mode="json"))


@report_issue_app.callback(invoke_without_command=True)
def report_issue(ctx: typer.Context) -> None:
    """Create a local bug report from a UTF-8 JSON object on stdin."""
    if ctx.invoked_subcommand is not None:
        return
    _run_report_command(create_report)


@report_issue_app.command("add")
def report_issue_add() -> None:
    """Append an update to an existing local bug report from stdin JSON."""
    _run_report_command(add_report_update)


class _CleanupCommand(TyperCommand):
    """Show a correct example with every usage error of this command."""

    def parse_args(self, ctx: Context, args: list[str]) -> list[str]:
        try:
            return super().parse_args(ctx, args)
        except UsageError as exc:
            exc.ctx = exc.ctx or ctx  # The option parser may not set it.
            problem = f"{exc.message.rstrip('.')}. " if exc.message else ""
            exc.message = (
                f"{problem}For example: dry-worker cleanup --older-than 7d --dry-run"
            )
            raise


async def _cleanup(
    window: Window, selected: tuple[str, ...], display: CleanupDisplay, dry_run: bool
) -> CleanupReport:
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    assert task is not None

    def interrupt(signum: int, frame: FrameType | None) -> None:
        # asyncio.run() raises on a second Ctrl+C, which would lose the report.
        task.cancel()

    # The loop's own handler makes Ctrl+C wake the loop even when the signal
    # arrives just before the loop waits. Cancelling directly, not in a loop
    # callback, lets confirm() see a Ctrl+C from while the preview was printed.
    loop.add_signal_handler(signal.SIGINT, lambda: None)
    signal.signal(signal.SIGINT, interrupt)
    try:
        report = await run_cleanup(
            window,
            selected,
            cleaners=CLEANERS,
            profiles=AccountProfiles(),
            ui=display,
            dry_run=dry_run,
        )
    finally:
        loop.remove_signal_handler(signal.SIGINT)  # Restores the default handler.
    if task.cancelling():  # Ctrl+C arrived after the last check in run_cleanup.
        while task.cancelling():
            task.uncancel()
        report = replace(report, status=CleanupStatus.INTERRUPTED)
    return report


@app.command(
    cls=_CleanupCommand,
    short_help=(
        "Permanently delete old worker conversations. "
        "Requires --older-than, for example 7d."
    ),
    epilog="\n\n".join(
        (
            "Examples:",
            "dry-worker cleanup --older-than 7d --dry-run",
            "dry-worker cleanup --backend claude --older-than 30d --dry-run",
            "dry-worker cleanup --backend claude --older-than 30d",
        )
    ),
)
def cleanup(
    older_than: str = typer.Option(
        ...,
        "--older-than",
        metavar="<Nd>",
        help=(
            "A positive whole number followed by d. For example, 7d means strictly "
            "older than 7 x 24 hours. There is no default. Required even with --dry-run."
        ),
    ),
    backend: str | None = typer.Option(
        None,
        "--backend",
        help=(
            "Limit cleanup to codex, claude, or agy. Omit to check all enabled backends."
        ),
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Preview matching conversations without deleting them.",
    ),
) -> None:
    """Permanently delete worker conversations older than the specified age.

    Only the dedicated worker profiles are cleaned. A preview is shown first, and
    deletion starts only after you confirm it in an interactive terminal. Deleted
    conversations cannot be resumed.
    """
    started_ns = time.time_ns()

    def operation() -> int:
        guard_recursion()
        window = parse_window(older_than, started_ns)
        selected = select_backends(backend, CLEANERS)
        display = CleanupDisplay(out, err)
        report = asyncio.run(_cleanup(window, selected, display, dry_run))
        display.show_result(report)
        return report.exit_code

    _command(operation, False)


@app.command()
def mcp() -> None:
    """Serve the dry-worker MCP tools over standard input and output."""

    def operation() -> int:
        runner = _runner("mcp")
        from drydock_agents.interfaces.mcp_server import serve

        asyncio.run(serve(runner))
        return 0

    _command(operation, False)


def main() -> None:
    try:
        code = app(standalone_mode=False)
    except NoArgsIsHelpError as exc:
        exc.show()
        code = exc.exit_code
    except UsageError as exc:
        command = exc.ctx.command_path if exc.ctx else "dry-worker"
        issue = diagnostic(
            "invalid_cli_usage", reason=exc.format_message(), command=command
        )
        code = _report_failure(WorkerError(issue), "--json" in sys.argv[1:])
    except typer.Abort:
        code = 1
    raise SystemExit(code)
