"""Execute a frozen selection. Only synthetic workloads are enabled."""

import asyncio
from collections import defaultdict
from time import monotonic_ns
from datetime import UTC, datetime
from itertools import groupby
from pathlib import Path
from .capacity import reserve
from .manifest import MANIFEST_SHA256, load_manifest
from .measure import compute_fingerprint, Usage, TrialResult
from .plan import expand, TrialSpec
from .report import render_campaign_report
from .scheduler import ExecResult, schedule, trial_key
from .store import CampaignStore, StoreError, _atomic_write_json


def stamp():
    return datetime.now(UTC).isoformat()


async def run_selected(args) -> int:
    store = CampaignStore(args.results_dir, args.campaign)
    kind = "sandbox" if args.sandbox else "live" if args.live else "fixture"
    m = load_manifest()
    all_trials = expand(m, args.campaign)
    rows = {(r["suite"], r["task"]): r for r in m["tasks"]}
    selected = expand(
        m, args.campaign, suite=args.suite, task=args.task, harness=args.harness
    )
    if args.rerun:
        if not args.mode or args.resume or args.all_selected:
            raise StoreError("Specify one rerun")
        selected = [
            t for t in selected if (t.pair_id, t.mode) == (args.rerun, args.mode)
        ]
        if len(selected) != 1:
            raise StoreError("Unknown pair")
    elif args.mode or (not args.all_selected and len(selected) != 2):
        raise StoreError("Select one pair or --all-selected")
    if kind == "sandbox" and (
        not args.source or len({t.pair_id for t in selected}) != 1
    ):
        raise StoreError("Sandbox requires a single pair and --source")
    with store.write_lock():
        if store.exists() != bool(args.resume or args.rerun):
            raise StoreError("Use --resume only for an existing campaign")
        prev = store.load_snapshot() if store.exists() else None
        slots = args.slots or (prev.slots if prev else 2)
        plan = dict(
            schema_version=1,
            campaign=args.campaign,
            slots=slots,
            run_kind=kind,
            manifest_sha256=MANIFEST_SHA256,
            manifest=m,
        )
        if prev and any(prev.plan.get(k) != v for k, v in plan.items()):
            raise StoreError("Campaign configuration changed")
        states = prev.plan.get("states", {}) if prev else {}
        plan["states"] = states
        history = defaultdict(list)
        for r in prev.results if prev else []:
            key = f"{r.pair_id}:{r.mode}"
            history[key].append(r)
            if r.attempt == 1:
                states[key] = r.outcome if r.cleaned else "unknown"
        if args.rerun:
            records = history[trial_key(selected[0])]
            if not records or not all(r.cleaned for r in records):
                raise StoreError("No recovered attempt")
        print(f"Selected {len(selected)} trial(s) in {kind} mode")
        for t in all_trials:
            key = trial_key(t)
            if states.get(key) in ("dispatching", "running"):
                states[key] = "unknown"
        store.save_plan(plan)
        pinned = dict(prev.pairs) if prev else {}
        digests = {}
        if kind == "sandbox":
            from .terminal import docker

            first = selected[0]
            if first.harness == "claude" and (
                first.suite != "terminal" or first.ordinal == 1
            ):
                tag = "offline-v1" if first.suite == "terminal" else "human-v1"
                digests[first.suite] = docker(
                    "image", "inspect", "--format", "{{.Id}}", "drydock-eval:" + tag
                )
                if first.suite == "terminal":
                    from .images import verify_task_source

                    verify_task_source(rows[first.suite, first.task], args.source)
                else:
                    from .humaneval import load_problem

                    load_problem(args.source, m, rows[first.suite, first.task])
        order = sum(len(v) for v in history.values())
        status = 0
        active: set[str] = set()
        overlaps = defaultdict(set)

        async def execute(t: TrialSpec):
            nonlocal order, status
            key = trial_key(t)
            row = rows[t.suite, t.task]
            from .doctor import run_doctor

            if (
                (kind == "live" and not run_doctor(t.harness).allowed)
                or kind == "sandbox"
                and (t.harness != "claude" or t.suite == "terminal" and t.ordinal != 1)
            ):
                states[key] = "blocked"
                status = 3
                return ExecResult(
                    "blocked",
                    reason="isolation_unverified"
                    if kind == "live"
                    else "unsupported_image",
                )
            if kind == "live":
                raise StoreError("Live transport is disabled")
            digest = digests.get(t.suite, "fixture:local")
            fp = compute_fingerprint(
                dict(
                    manifest=MANIFEST_SHA256,
                    row=row,
                    kind=kind,
                    slots=slots,
                    harness=t.harness,
                    digest=digest,
                )
            )
            pair = dict(
                schema_version=1,
                campaign=args.campaign,
                pair_id=t.pair_id,
                suite=t.suite,
                task_id=t.task,
                harness=t.harness,
                ordinal=t.ordinal,
                fingerprint=fp,
            )
            if pinned.get(t.pair_id, pair) != pair:
                raise StoreError("Image or settings changed")
            pinned[t.pair_id] = pair
            store.save_pair(t.pair_id, pair)
            attempt = 1 + max((r.attempt for r in history[key]), default=0)
            marker = store.result_path(t.pair_id, t.mode, attempt).with_suffix(
                ".started"
            )
            if marker.exists():
                raise StoreError("Unresolved dispatch")
            order += 1
            seq = order
            _atomic_write_json(marker, dict(state="dispatching", order=seq))
            if attempt == 1:
                states[key] = "dispatching"
            store.save_plan(plan)
            start = stamp()
            wait = monotonic_ns() - queued
            for other in active:
                overlaps[key].add(other)
                overlaps[other].add(key)
            active.add(key)
            try:
                data: dict
                if kind == "sandbox":
                    with reserve(
                        Path.home() / ".drydock-eval/state/leases",
                        t.harness,
                        t.harness,
                        slots=slots,
                    ):
                        if t.suite == "terminal":
                            from .terminal import execute as terminal

                            data = await terminal(args.source, t.mode, digest)
                        else:
                            from .humaneval import execute as human

                            data = human(args.source, row, t.mode, digest)
                else:
                    await asyncio.sleep(0)
                    data = dict(
                        reward=1,
                        input=16,
                        cached=3,
                        output=7,
                        container_id=f"fixture-{seq}",
                        elapsed_ns=1_000_000_000,
                    )
                passed = data["reward"] == 1
                outcome = "passed" if passed else "failed_verification"
                r = TrialResult(
                    campaign=args.campaign,
                    pair_id=t.pair_id,
                    suite=t.suite,
                    task_id=t.task,
                    ordinal=t.ordinal,
                    harness=t.harness,
                    mode=t.mode,
                    attempt=attempt,
                    run_kind=kind,
                    fingerprint=fp,
                    order=seq,
                    elapsed_ns=data["elapsed_ns"],
                    outcome=outcome,
                    verified=passed,
                    reward=data["reward"],
                    usage=Usage(
                        data["input"],
                        data["cached"],
                        data["output"],
                        "round",
                        "fixture",
                        "synthetic",
                    ),
                    queue_ns=wait,
                    model="fixture-model",
                    effort=None,
                    reason_code=None,
                    cleaned=True,
                    configured={"mode": t.mode, "slots": slots},
                    observed={"mode": t.mode},
                    started_at=start,
                    ended_at=stamp(),
                    image_digest=digest,
                    container_id=data["container_id"],
                    overlaps=sorted(overlaps[key]),
                    stage="verify",
                    exit_code=0,
                    versions={"source": "fixture"},
                )
                store.save_result(r)
                marker.unlink()
                if attempt == 1:
                    states[key] = outcome
                store.save_plan(plan)
                return ExecResult(outcome)
            finally:
                active.discard(key)

        for _, group in groupby(selected, lambda t: (t.suite, t.task)):
            items = list(group)
            queued = monotonic_ns()
            results = await schedule(
                items,
                execute,
                max_slots=slots,
                prior_states={} if args.rerun else states,
            )
            for result in results:
                if result.status in ("blocked", "unknown", "deferred"):
                    status = 3
                    if not args.rerun:
                        states[trial_key(result.trial)] = result.status
            store.save_plan(plan)
            store.write_report(render_campaign_report(store.load_snapshot()))
            if any(r.status == "unknown" for r in results):
                break
        print(store.report_path)
        return status
