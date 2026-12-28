"""CLI entry point for drydock_eval (`python -m drydock_eval`)."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from drydock_eval.images import runtime_tag
from drydock_eval.report import rebuild_report
from drydock_eval import store as storage
from drydock_eval.store import StoreError, validate_campaign


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="drydock_eval")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init = subparsers.add_parser("init", help="Log in or check harness login status")
    init.add_argument("--harness", required=True, choices=("claude", "codex", "agy"))
    init.add_argument("--runtime", default=runtime_tag())
    init.add_argument("--check", action="store_true", help="Only show login status")

    smoke = subparsers.add_parser(
        "smoke", help="Synthetic Docker pair without inference"
    )
    smoke.add_argument("--docker", action="store_true", required=True)
    action = smoke.add_mutually_exclusive_group()
    action.add_argument("--recover", action="store_true")
    action.add_argument("--wiring", action="store_true")
    action.add_argument("--boundary", action="store_true")
    action.add_argument("--fault", choices=("error", "timeout"))
    smoke.add_argument("--task")
    smoke.add_argument("--source", type=Path)
    smoke.add_argument("--runtime")
    smoke.add_argument("--harness", choices=("claude", "codex", "agy"))

    doctor = subparsers.add_parser(
        "doctor", help="Show subscription eligibility without accessing credentials"
    )
    doctor.add_argument("--harness", required=True, choices=("claude", "codex", "agy"))
    run_p = subparsers.add_parser("run", help="Run an evaluation campaign")
    run_p.add_argument("--runtime")
    run_p.add_argument("--model", help="Model for both modes (required for --live)")
    run_p.add_argument("--effort", help="Effort for both modes (live only)")
    run_p.add_argument("--campaign", required=True)
    run_p.add_argument("--results-dir", type=Path, default=storage.RUN_ROOT / "results")
    run_p.add_argument("--slots", type=int, choices=(1, 2))
    run_p.add_argument("--suite")
    run_p.add_argument("--task")
    run_p.add_argument("--harness", choices=("claude", "codex", "agy"))
    run_p.add_argument("--source", type=Path)
    run_p.add_argument("--all-selected", action="store_true")
    run_p.add_argument("--resume", action="store_true")
    run_p.add_argument("--rerun", metavar="PAIR_ID")
    run_p.add_argument("--mode", choices=("native", "dry"))
    mode_group = run_p.add_mutually_exclusive_group(required=True)
    mode_group.add_argument("--fixture", action="store_true")
    mode_group.add_argument("--live", action="store_true")

    plan = subparsers.add_parser(
        "plan", help="Preview the fixed subset without network access"
    )
    plan.add_argument("--campaign", required=True)
    plan.add_argument("--results-dir", type=Path, default=storage.RUN_ROOT / "results")
    plan.add_argument("--suite")
    plan.add_argument("--harness", choices=("claude", "codex", "agy"))
    plan.add_argument("--task")
    plan.add_argument("--slots", type=int, choices=(1, 2))

    rep_p = subparsers.add_parser("report", help="Rebuild report from stored JSON")
    rep_p.add_argument("--campaign", required=True, action="append")
    rep_p.add_argument("--format", choices=("markdown", "json", "csv"))
    rep_p.add_argument("--output", type=Path)
    rep_p.add_argument("--results-dir", type=Path, default=storage.RUN_ROOT / "results")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
        return code

    try:
        if args.command == "init":
            from .login import run_init

            return run_init(args.harness, args.runtime, args.check)
        if args.command == "smoke":
            import asyncio
            from .terminal import recover, smoke
            from .capacity import recover_smoke

            if args.recover:
                recover_smoke(recover)
                return 0
            if args.boundary:
                args.harness = args.harness or "claude"
            if not all((args.source, args.task, args.harness)):
                return 2
            pair = asyncio.run(
                smoke(
                    args.source,
                    args.task,
                    args.harness,
                    args.runtime,
                    wiring=args.wiring,
                    prove=args.boundary,
                    fault=args.fault,
                )
            )
            print(json.dumps(pair))
            return 0
        if args.command == "doctor":
            from .doctor import run_doctor
            from dataclasses import asdict

            if args.harness == "claude":
                from .live import offline_checks

                print(json.dumps(offline_checks(), indent=2))
                return 3
            result = run_doctor(args.harness)
            print(json.dumps(asdict(result), indent=2))
            return 0 if result.allowed else 3
        if args.command == "run" and args.live and not (args.model and args.harness):
            print("--live requires --model and --harness", file=sys.stderr)
            return 2
        if args.command == "run" and args.effort is not None:
            if not args.live or not args.effort.strip():
                print("--effort requires --live and a nonblank value", file=sys.stderr)
                return 2
        if getattr(args, "suite", None) is not None:
            from .manifest import load_manifest

            if args.suite not in load_manifest()["suites"]:
                print(f"Unknown --suite: {args.suite}", file=sys.stderr)
                return 2
        if args.command != "report":
            validate_campaign(args.campaign)
        if args.command == "plan":
            from .manifest import load_manifest, MANIFEST_SHA256
            from .plan import expand, summarize
            from .store import CampaignStore

            store = CampaignStore(args.results_dir, args.campaign)
            snapshot = store.load_snapshot() if store.exists() else None
            trials = expand(
                load_manifest(),
                args.campaign,
                suite=args.suite,
                task=args.task,
                harness=args.harness,
            )
            if snapshot and (
                snapshot.plan.get("manifest_sha256") != MANIFEST_SHA256
                or args.slots
                and args.slots != snapshot.slots
            ):
                raise StoreError("Campaign settings differ from this plan")
            records = (
                [r.to_dict() for r in snapshot.primary_results()] if snapshot else []
            )
            if snapshot:
                for key, state in snapshot.plan.get("states", {}).items():
                    pair, mode = key.rsplit(":", 1)
                    records.append(dict(pair_id=pair, mode=mode, status=state))
            print(
                json.dumps(
                    dict(
                        slots=args.slots or (snapshot.slots if snapshot else 2),
                        **summarize(trials, records),
                    ),
                    indent=2,
                )
            )
            return 0
        if args.command == "report":
            if len(args.campaign) > 1 or args.format or args.output:
                from .export import ExportError, export_report

                try:
                    content = export_report(
                        args.results_dir,
                        args.campaign,
                        args.format or "markdown",
                        args.output,
                    )
                except ExportError as exc:
                    print(exc, file=sys.stderr)
                    return 2
                print(content, end="")
                return 0
            report_path, _ = rebuild_report(args.results_dir, args.campaign[0])
            print(f"Report written to {report_path}")
            return 0

        if args.command == "run":
            if not args.fixture or any(
                (
                    args.harness,
                    args.suite,
                    args.task,
                    args.source,
                    args.all_selected,
                    args.resume,
                    args.rerun,
                    args.mode,
                )
            ):
                from .campaign import run_selected
                import asyncio

                return asyncio.run(run_selected(args))
            from drydock_eval.agent import run_fixture_pair

            results, report_path = run_fixture_pair(
                results_root=args.results_dir,
                campaign=args.campaign,
                slots=args.slots or 2,
            )
            print(
                f"Completed {len(results)} fixture trials for {args.campaign}. "
                f"Report: {report_path}"
            )
            return 0
    except ValueError as exc:
        print(f"Invalid request or stored data ({type(exc).__name__})", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        detail = f": {exc}" if args.command == "smoke" else ""
        print(f"Environment error: {type(exc).__name__}{detail}", file=sys.stderr)
        return 3
    return 2


def supervise(command: Sequence[str]) -> int:
    """Run a live batch in its own session, so Ctrl+C reaches only the batch.

    The terminal signals the whole foreground group. Without this, the docker
    commands of the running trial would stop together with the first Ctrl+C.
    """
    import signal
    import subprocess

    child = subprocess.Popen(command, start_new_session=True)
    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, lambda received, _: child.send_signal(received))
    code = child.wait()
    return 128 - code if code < 0 else code


if __name__ == "__main__":
    if sys.argv[1:2] == ["run"] and "--live" in sys.argv:
        entry = "import sys; from drydock_eval.__main__ import main; sys.exit(main())"
        raise SystemExit(supervise([sys.executable, "-c", entry, *sys.argv[1:]]))
    raise SystemExit(main())
