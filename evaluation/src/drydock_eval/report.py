"""Pure-stdlib offline report generator. Never imports Harbor or runs harnesses."""

from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from drydock_eval.measure import (
    NON_QUALIFYING_OUTCOMES,
    QUALIFYING_OUTCOMES,
    TrialResult,
    redact_secrets,
)
from drydock_eval.store import CampaignSnapshot, CampaignStore, StoreError


@dataclass(frozen=True)
class MetricSummary:
    name: str
    n: int
    native_median: float | None
    dry_median: float | None
    savings_pct_median: float | None
    ratio_n: int
    native_total: float | None
    dry_total: float | None
    dry_lower: int


@dataclass(frozen=True)
class GroupSummary:
    campaign: str
    run_kind: str
    slots: int
    harness: str
    suite: str
    native_passed: int
    native_denom: int
    dry_passed: int
    dry_denom: int
    both_passed: int
    native_only: int
    dry_only: int
    both_failed: int
    incomplete: int
    non_qualifying: dict[str, dict[str, int]]
    metrics: list[MetricSummary]


def _extract_metric(result: TrialResult, metric: str) -> float | None:
    if metric == "elapsed_s":
        if result.elapsed_ns is None or result.elapsed_ns < 0:
            return None
        return result.elapsed_ns / 1_000_000_000
    if metric == "input":
        return float(result.usage.input) if result.usage.input is not None else None
    if metric == "cached":
        return float(result.usage.cached) if result.usage.cached is not None else None
    if metric == "uncached":
        val = result.usage.uncached()
        return float(val) if val is not None else None
    if metric == "output":
        return float(result.usage.output) if result.usage.output is not None else None
    if metric == "total":
        val = result.usage.total()
        return float(val) if val is not None else None
    raise ValueError(f"Unknown metric: {metric!r}")


def _compute_metric_summary(
    both_passed_pairs: list[tuple[TrialResult, TrialResult]], metric: str
) -> MetricSummary:
    native_vals: list[float] = []
    dry_vals: list[float] = []
    pcts: list[float] = []
    for native, dry in both_passed_pairs:
        n_val = _extract_metric(native, metric)
        d_val = _extract_metric(dry, metric)
        if n_val is None or d_val is None:
            continue
        native_vals.append(n_val)
        dry_vals.append(d_val)
        if n_val != 0.0:
            pcts.append(100.0 * (n_val - d_val) / n_val)
    return MetricSummary(
        name=metric,
        n=len(native_vals),
        native_median=statistics.median(native_vals) if native_vals else None,
        dry_median=statistics.median(dry_vals) if dry_vals else None,
        savings_pct_median=statistics.median(pcts) if pcts else None,
        ratio_n=len(pcts),
        native_total=sum(native_vals) if native_vals else None,
        dry_total=sum(dry_vals) if dry_vals else None,
        dry_lower=sum(d < n for n, d in zip(native_vals, dry_vals, strict=True)),
    )


def comparable(native: TrialResult, dry: TrialResult) -> bool:
    return (
        native.fingerprint == dry.fingerprint
        and native.task_id == dry.task_id
        and native.image_digest == dry.image_digest
        and native.model == dry.model
        and native.effort == dry.effort
        and native.versions == dry.versions
        and native.cleaned
        and dry.cleaned
        and native.outcome in QUALIFYING_OUTCOMES
        and dry.outcome in QUALIFYING_OUTCOMES
    )


def summarize_snapshot(
    snapshot: CampaignSnapshot, *, combined: bool = False
) -> list[GroupSummary]:
    """Compute grouped quality and performance summaries from primary attempts."""
    for res in snapshot.results:
        if res.run_kind != snapshot.run_kind:
            raise StoreError(
                f"Cannot mix run_kind {res.run_kind!r} into {snapshot.run_kind!r} report"
            )

    grouped: dict[tuple[str, str], list[TrialResult]] = defaultdict(list)
    for res in snapshot.primary_results():
        grouped[(res.harness, "all" if combined else res.suite)].append(res)

    summaries: list[GroupSummary] = []
    for harness, suite in sorted(grouped):
        items = grouped[(harness, suite)]
        native_passed = 0
        native_denom = 0
        dry_passed = 0
        dry_denom = 0
        non_qualifying: dict[str, dict[str, int]] = {"native": {}, "dry": {}}
        by_pair: dict[str, dict[str, TrialResult]] = defaultdict(dict)

        for res in items:
            by_pair[res.pair_id][res.mode] = res
            if res.outcome in QUALIFYING_OUTCOMES:
                if res.mode == "native":
                    native_denom += 1
                    if res.outcome == "passed":
                        native_passed += 1
                else:
                    dry_denom += 1
                    if res.outcome == "passed":
                        dry_passed += 1
            elif res.outcome in NON_QUALIFYING_OUTCOMES:
                counts = non_qualifying[res.mode]
                counts[res.outcome] = counts.get(res.outcome, 0) + 1

        both_passed = 0
        native_only = 0
        dry_only = 0
        both_failed = 0
        incomplete = 0
        both_passed_pairs: list[tuple[TrialResult, TrialResult]] = []

        for pair_id in sorted(by_pair):
            pair_modes = by_pair[pair_id]
            native = pair_modes.get("native")
            dry = pair_modes.get("dry")
            if native is None or dry is None or not comparable(native, dry):
                incomplete += 1
                continue
            if native.outcome == "passed" and dry.outcome == "passed":
                both_passed += 1
                both_passed_pairs.append((native, dry))
            elif native.outcome == "passed":
                native_only += 1
            elif dry.outcome == "passed":
                dry_only += 1
            else:
                both_failed += 1

        metrics = [
            _compute_metric_summary(both_passed_pairs, name)
            for name in ("elapsed_s", "input", "cached", "uncached", "output", "total")
        ]
        summaries.append(
            GroupSummary(
                campaign=snapshot.campaign,
                run_kind=snapshot.run_kind,
                slots=snapshot.slots,
                harness=harness,
                suite=suite,
                native_passed=native_passed,
                native_denom=native_denom,
                dry_passed=dry_passed,
                dry_denom=dry_denom,
                both_passed=both_passed,
                native_only=native_only,
                dry_only=dry_only,
                both_failed=both_failed,
                incomplete=incomplete,
                non_qualifying=non_qualifying,
                metrics=metrics,
            )
        )
    return summaries


def _fmt_num(value: float | None, *, suffix: str = "") -> str:
    if value is None:
        return "n/a"
    return f"{value:.2f}{suffix}"


def _fmt_int(value: int | None) -> str:
    return "n/a" if value is None else str(value)


def render_campaign_report(snapshot: CampaignSnapshot) -> str:
    """Render a deterministic Markdown report from a validated CampaignSnapshot."""
    primary = snapshot.primary_results()
    summaries = summarize_snapshot(snapshot)
    lines: list[str] = [
        f"# Evaluation Report: {snapshot.campaign}",
        "",
        f"- Run Kind: `{snapshot.run_kind}`",
        f"- Schema Version: `{snapshot.plan['schema_version']}`",
        f"- Slots: `{snapshot.slots}`",
    ]
    if "evaluation_version" in snapshot.plan:
        lines.append(f"- Evaluation Version: `{snapshot.plan['evaluation_version']}`")
    if snapshot.run_kind == "fixture":
        lines.extend(
            [
                "",
                "> [!NOTE]",
                "> Fixture run (offline synthetic data). Must not be merged with live results.",
            ]
        )

    if snapshot.plan.get("manifest_sha256"):
        from .plan import expand

        states = snapshot.plan.get("states", {})
        lines.extend(
            [
                "",
                "## Coverage",
                "",
                "| Harness | Suite | Recorded | Blocked | Deferred | Unknown | Pending |",
                "|---|---|---:|---:|---:|---:|---:|",
            ]
        )
        primary_keys = {f"{r.pair_id}:{r.mode}" for r in primary}
        groups = defaultdict(list)
        for trial in expand(snapshot.plan["manifest"], snapshot.campaign):
            key = f"{trial.pair_id}:{trial.mode}"
            if "selection" in snapshot.plan and key not in snapshot.plan["selection"]:
                continue
            state = "recorded" if key in primary_keys else states.get(key, "pending")
            if states.get(key) == "unknown":
                state = "unknown"
            groups[trial.harness, trial.suite].append(
                state
                if state in ("recorded", "pending", "blocked", "deferred")
                else "unknown"
            )
        for (harness, suite), items in sorted(groups.items()):
            line = " | ".join(
                str(items.count(k))
                for k in ("recorded", "blocked", "deferred", "unknown", "pending")
            )
            lines.append(f"| {harness} | {suite} | {line} |")
        if snapshot.plan.get("blocked_reason"):
            lines.append(
                "Isolation / live gate blocked: " + snapshot.plan["blocked_reason"]
            )
    for group in summaries:
        lines.extend(
            [
                "",
                f"## Group: {group.harness} / {group.suite}",
                "",
                "| Native Pass | Dry Pass | Both Pass | Native Only | Dry Only | Both Fail | Incomplete |",
                "| --- | --- | --- | --- | --- | --- | --- |",
                (
                    f"| {group.native_passed}/{group.native_denom} "
                    f"| {group.dry_passed}/{group.dry_denom} "
                    f"| {group.both_passed} "
                    f"| {group.native_only} "
                    f"| {group.dry_only} "
                    f"| {group.both_failed} "
                    f"| {group.incomplete} |"
                ),
            ]
        )
        if group.native_denom and group.dry_denom:
            diff = 100 * (
                group.dry_passed / group.dry_denom
                - group.native_passed / group.native_denom
            )
            lines.append(f"Dry minus Native pass rate {diff:+.2f} pp")
        else:
            lines.append("Pass rate difference N/A")
        non_q_parts: list[str] = []
        for mode in ("native", "dry"):
            for outcome, count in sorted(group.non_qualifying[mode].items()):
                non_q_parts.append(f"{mode}:{outcome}={count}")
        if non_q_parts:
            lines.append("")
            lines.append(f"Non-qualifying outcomes: {', '.join(non_q_parts)}")

        lines.extend(
            [
                "",
                "| Metric | n | Native Median | Dry Median | Savings % Median | Ratio n |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
        )
        for m in group.metrics:
            lines.append(
                f"| {m.name} | {m.n} | {_fmt_num(m.native_median)} "
                f"| {_fmt_num(m.dry_median)} | {_fmt_num(m.savings_pct_median, suffix='%')} "
                f"| {m.ratio_n} |"
            )

    if snapshot.run_kind == "live" and primary:
        pairs = defaultdict(dict)
        for result in sorted(primary, key=lambda r: r.order):
            pairs[result.pair_id][result.mode] = result

        def cell(by_mode, mode):
            if mode not in by_mode:
                return "—"
            result = by_mode[mode]
            u = result.usage
            counts = " / ".join(
                _fmt_int(n)
                for n in (
                    u.plain_input if result.harness == "claude" else u.uncached(),
                    u.cache_creation,
                    u.cached,
                    u.output,
                )
            )
            return " ".join(
                filter(
                    None,
                    [
                        result.outcome,
                        result.reason_code,
                        result.observed.get("model"),
                        "denials="
                        + _fmt_int(result.observed.get("permission_denials")),
                        f"reward={result.reward}",
                        _fmt_num(_extract_metric(result, "elapsed_s")) + "s",
                        counts,
                        u.missing_reason,
                        result.run_kind == "live"
                        and result.overlaps
                        and "overlap=" + ",".join(result.overlaps),
                    ],
                )
            )

        lines.extend(
            [
                "",
                f"## {primary[0].harness} pairs",
                "",
                "Tokens in order — plain input / cache creation / cache read / output",
                "",
                "| Task | Requested model | Native | Dry |",
                "| --- | --- | --- | --- |",
            ]
        )
        for by_mode in pairs.values():
            first = next(iter(by_mode.values()))
            lines.append(
                f"| {first.task_id} | {first.model} | {cell(by_mode, 'native')} "
                f"| {cell(by_mode, 'dry')} |"
            )
    else:
        lines.extend(
            [
                "",
                "## Primary Trials",
                "",
                "| Ordinal | Pair | Mode | Outcome | Elapsed (s) | Input | Cached | Uncached | Output | Total | Verified | Cleaned | Reason |",
                "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for res in primary:
            elapsed_s = _extract_metric(res, "elapsed_s")
            reason = redact_secrets(res.reason_code) if res.reason_code else ""
            lines.append(
                f"| {res.ordinal} | {res.pair_id} | {res.mode} | {res.outcome} "
                f"| {_fmt_num(elapsed_s)} | {_fmt_int(res.usage.input)} "
                f"| {_fmt_int(res.usage.cached)} | {_fmt_int(res.usage.uncached())} "
                f"| {_fmt_int(res.usage.output)} | {_fmt_int(res.usage.total())} "
                f"| {res.verified} | {res.cleaned} | {reason} |"
            )

    reruns = [r for r in snapshot.results if r not in primary]
    if reruns:
        lines.extend(
            [
                "",
                "## Appendix: Reruns",
                "",
                "| Pair | Mode | Attempt | Outcome | Elapsed (s) | Verified | Cleaned | Reason |",
                "| --- | --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for res in reruns:
            lines.append(
                f"| {res.pair_id} | {res.mode} | {res.attempt} | {res.outcome} "
                f"| {_fmt_num(_extract_metric(res, 'elapsed_s'))} "
                f"| {res.verified} | {res.cleaned} | {redact_secrets(res.reason_code or '')} |"
            )

    return "\n".join(lines) + "\n"


def rebuild_report(results_root: Path, campaign: str) -> tuple[Path, str]:
    """Load a campaign snapshot and write its deterministic Markdown report."""
    store = CampaignStore(results_root, campaign)
    if not store.exists():
        raise StoreError("Missing campaign")
    with store.write_lock():
        snapshot = store.load_snapshot()
        markdown = render_campaign_report(snapshot)
        path = store.write_report(markdown)
    return path, markdown
