"""Offline exports of validated campaigns."""

import csv
import io
import json
from collections import defaultdict
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from .manifest import load_manifest
from .measure import SCHEMA_VERSION, TrialResult, sanitize_value
from .plan import expand
from .report import _extract_metric, comparable, summarize_snapshot
from .store import CampaignSnapshot, CampaignStore, StoreError, atomic_replace_text

Row = dict[str, Any]
FIELDS = (
    "campaign harness suite task_id mode attempt primary model effort observed_model "
    "outcome reason_code reward elapsed_s input cached uncached cache_creation output "
    "total missing_reason permission_denials overlaps cleaned started_at ended_at"
).split()


class ExportError(StoreError):
    """Safe to display without including untrusted record contents."""


class TrialRow(dict[str, Any]):
    """Keep pair metadata out of the serialized trial fields."""

    pair_id: str
    eligible: bool


def _trial(r: TrialResult, primary: bool) -> Row:
    u = r.usage
    return dict(
        campaign=r.campaign,
        harness=r.harness,
        suite=r.suite,
        task_id=r.task_id,
        mode=r.mode,
        attempt=r.attempt,
        primary=primary,
        model=r.model,
        effort=r.effort,
        observed_model=r.observed.get("model"),
        outcome=r.outcome,
        reason_code=r.reason_code,
        reward=r.reward,
        elapsed_s=_extract_metric(r, "elapsed_s"),
        input=u.input,
        cached=u.cached,
        uncached=u.uncached(),
        cache_creation=u.cache_creation,
        output=u.output,
        total=u.total(),
        missing_reason=u.missing_reason,
        permission_denials=r.observed.get("permission_denials"),
        overlaps=r.overlaps,
        cleaned=r.cleaned,
        started_at=r.started_at,
        ended_at=r.ended_at,
    )


def _settings(s: CampaignSnapshot, harnesses: set[str]) -> Row:
    plan = s.plan
    first = min(s.results, key=lambda r: (r.pair_id, r.mode, r.attempt), default=None)
    configs = [*s.pairs.values(), *(r.configured for r in s.results)]
    digests = {c.get("runtime_digest") for c in configs}
    digests.add(plan.get("runtime_digest"))
    digests.update(r.observed.get("runtime_digest") for r in s.results)
    versions = {c.get("cli_version") for c in configs}
    versions.add(plan.get("cli_version"))
    versions.update(r.versions.get("cli") for r in s.results)
    return dict(
        campaign=s.campaign,
        harness=", ".join(sorted(harnesses)) or None,
        model=plan.get("model") or (first.model if first else None),
        effort=plan.get("effort") or (first.effort if first else None),
        cli_version=", ".join(sorted(filter(None, versions))) or None,
        blocked_reason=plan.get("blocked_reason"),
        evaluation_version=plan.get("evaluation_version"),
        runtime_digests=sorted(filter(None, digests)),
    )


def aggregate(snapshots: list[CampaignSnapshot]) -> Row:
    snapshots = sorted(snapshots, key=lambda s: s.campaign)
    base = snapshots[0]
    for previous, current in zip(snapshots, snapshots[1:], strict=False):
        if previous.campaign == current.campaign:
            raise ExportError(f"Duplicate campaign {current.campaign}")
    for s in snapshots:
        if s.run_kind != base.run_kind:
            raise ExportError(
                f"Conflicting run_kind for {base.campaign} and {s.campaign}"
            )
        for key in ("evaluation_version", "manifest_sha256"):
            if (key in s.plan) != (key in base.plan) or s.plan.get(
                key
            ) != base.plan.get(key):
                raise ExportError(
                    f"Conflicting {key} for {base.campaign} and {s.campaign}"
                )

    manifest = load_manifest()
    coverage: dict[tuple[str, str], Row] = {}
    order = {}
    for t in expand(manifest, base.campaign):
        order.setdefault((t.suite, t.task), len(order))
        row = coverage.setdefault(
            (t.harness, t.suite),
            dict(
                harness=t.harness,
                suite=t.suite,
                recorded=0,
                blocked=0,
                deferred=0,
                unknown=0,
                pending=0,
                reruns=0,
            ),
        )
        row["pending"] += 1

    settings, groups, trials = [], [], []
    claimed = {}
    totals: dict[str, list[TrialResult]] = defaultdict(list)
    for s in snapshots:
        plan = s.plan
        states = plan.get("states", {})
        primary = {(r.pair_id, r.mode): r for r in s.primary_results()}
        owned = {(r.harness, r.suite) for r in s.results}
        owned.update((p["harness"], p["suite"]) for p in s.pairs.values())
        for t in expand(manifest, s.campaign):
            key = f"{t.pair_id}:{t.mode}"
            group = t.harness, t.suite
            if "selection" in plan:
                selected = key in plan["selection"]
            else:
                selected = plan.get("harness") == t.harness
            if selected or key in states:
                owned.add(group)
            if (t.pair_id, t.mode) in primary:
                continue
            state = states.get(key, "pending")
            if state != "pending":
                row = coverage[group]
                row["pending"] -= 1
                row[state if state in ("blocked", "deferred") else "unknown"] += 1
        for group in sorted(owned):
            if group in claimed:
                label = " / ".join(group) if group in coverage else "harness and suite"
                raise ExportError(
                    f"Overlapping {label} in campaigns {claimed[group]} and {s.campaign}"
                )
            claimed[group] = s.campaign
        settings.append(_settings(s, {h for h, _ in owned}))
        groups.extend(asdict(g) for g in summarize_snapshot(s))
        for r in sorted(s.results, key=lambda r: r.pair_id):
            chosen = primary[r.pair_id, r.mode] is r
            trial = TrialRow(sanitize_value(_trial(r, chosen)))
            trial.pair_id = r.pair_id
            other = primary.get((r.pair_id, "dry" if r.mode == "native" else "native"))
            trial.eligible = (
                chosen
                and other is not None
                and r.outcome == other.outcome == "passed"
                and comparable(r, other)
            )
            trials.append(trial)
            row = coverage.get((r.harness, r.suite))
            if row is not None:
                if chosen:
                    row["pending"] -= 1
                    unknown = states.get(f"{r.pair_id}:{r.mode}") == "unknown"
                    row["unknown" if unknown else "recorded"] += 1
                else:
                    row["reruns"] += 1
            if chosen:
                # Pair identifiers need only be unique within their campaign.
                totals[r.harness].append(
                    replace(r, pair_id=f"{s.campaign}:{r.pair_id}")
                )

    for harness, results in sorted(totals.items()):
        names = sorted({r.campaign for r in results})
        source = next(s for s in snapshots if s.campaign == names[0])
        combined = replace(source, campaign=", ".join(names), results=results)
        groups.extend(asdict(g) for g in summarize_snapshot(combined, combined=True))
    trials.sort(
        key=lambda r: (
            order.get((r["suite"], r["task_id"]), len(order)),
            r["suite"],
            r["task_id"],
            r["harness"],
            r["mode"] != "native",
            r["attempt"],
        )
    )
    return dict(
        schema_version=SCHEMA_VERSION,
        run_kind=base.run_kind,
        settings=sanitize_value(settings),
        coverage=list(coverage.values()),
        groups=sanitize_value(groups),
        trials=trials,
    )


def render_csv(data: Row) -> str:
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(FIELDS)
    for trial in data["trials"]:
        row = []
        for field in FIELDS:
            value = trial[field]
            if field == "overlaps":
                value = ";".join(value)
            if isinstance(value, str) and value.startswith(("=", "+", "-", "@")):
                value = "'" + value
            row.append(value)
        writer.writerow(row)
    return stream.getvalue()


def _cell(value: Any) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.2f}"
    if isinstance(value, list):
        value = "; ".join(value)
    return str(value).replace("|", r"\|").replace("\n", " ").replace("\r", " ")


def _table(rows: list[Row]) -> list[str]:
    if not rows:
        return ["None", ""]
    keys = list(rows[0])
    lines = ["| " + " | ".join(keys) + " |", "|" + "---|" * len(keys)]
    for row in rows:
        lines.append("| " + " | ".join(_cell(row[k]) for k in keys) + " |")
    return [*lines, ""]


def _passes(group: Row) -> Row:
    row = {}
    rates = []
    for mode in ("native", "dry"):
        n = group.get(mode + "_denom", 0)
        passed = group.get(mode + "_passed", 0)
        rate = 100 * passed / n if n else None
        rates.append(rate)
        row[mode.title() + " pass"] = f"{passed}/{n} ({rate:.2f}%)" if n else None
    native, dry = rates
    row["Pass rate difference (pp)"] = (
        dry - native if dry is not None and native is not None else None
    )
    return row


def _total(metric: Row, mode: str) -> float | int | None:
    value = metric.get(mode + "_total")
    return int(value) if value is not None and metric["name"] != "elapsed_s" else value


# What the comparison is judged on; the other token counts are reference only.
PRIMARY = {
    "uncached": "uncached input tokens",
    "output": "output tokens",
    "elapsed_s": "time (s)",
}
REFERENCE = {
    "cached": "cached input tokens",
    "input": "input tokens",
    "total": "total tokens",
}


def _difference(native: float | None, dry: float | None) -> float | None:
    return 100 * (dry - native) / native if native and dry is not None else None


def _difference_label(label: str) -> str:
    return label.removesuffix(" (s)").capitalize() + " difference (%)"


def _overview(harness: str, group: Row, settings: list[Row]) -> Row:
    configs = [
        s for s in settings if s["campaign"] in group.get("campaign", "").split(", ")
    ]
    row = {"Harness": harness}
    for key in ("model", "effort"):
        row[key.title()] = (
            ", ".join(dict.fromkeys(s[key] for s in configs if s[key])) or None
        )
    row.update(_passes(group))
    metrics = {m["name"]: m for m in group.get("metrics", [])}
    for key, label in PRIMARY.items():
        m = metrics.get(key, {})
        native, dry = _total(m, "native"), _total(m, "dry")
        row["Native " + label] = native
        row["Dry " + label] = dry
        row[_difference_label(label)] = _difference(native, dry)
    return row


def _metrics(group: Row) -> list[str]:
    rows = []
    metrics = {m["name"]: m for m in group["metrics"]}
    for key, label in (PRIMARY | REFERENCE).items():
        m = metrics[key]
        native, dry = _total(m, "native"), _total(m, "dry")
        rows.append(
            {
                "Metric": label.capitalize()
                + (" (reference)" if key in REFERENCE else ""),
                "Pairs": m["n"],
                "Native total": native,
                "Dry total": dry,
                "Difference (%)": _difference(native, dry),
            }
        )
    return _table(rows)


def _detail(pair: dict[str, TrialRow]) -> Row:
    first = next(iter(pair.values()))
    native, dry = pair.get("native", {}), pair.get("dry", {})
    row = {
        "Task": first["task_id"],
        "Native result": native.get("outcome"),
        "Dry result": dry.get("outcome"),
    }
    for key, label in PRIMARY.items():
        n, d = native.get(key), dry.get(key)
        row["Native " + label] = n
        row["Dry " + label] = d
        row[_difference_label(label)] = _difference(n, d) if first.eligible else None
    notes = []
    for mode, trial in pair.items():
        details = [trial["reason_code"], trial["missing_reason"]]
        if not trial["cleaned"]:
            details.append("uncleaned")
        if trial["overlaps"]:
            details.append("overlaps " + ", ".join(trial["overlaps"]))
        notes.extend(f"{mode.title()} {detail}" for detail in details if detail)
    if native.get("outcome") == dry.get("outcome") == "passed" and not first.eligible:
        notes.append("Not comparable")
    row["Notes"] = "; ".join(notes)
    return row


def render_markdown(data: Row) -> str:
    lines = [f"# Evaluation Report ({data['run_kind']})", ""]
    for section in ("settings", "coverage"):
        lines.extend([f"## {section.title()}", ""])
        lines.extend(
            _table(
                [
                    {
                        k.replace("_", " ").capitalize().replace("Cli ", "CLI "): v
                        or None
                        if isinstance(v, list)
                        else v
                        for k, v in row.items()
                    }
                    for row in data[section]
                ]
            )
        )

    totals = {g["harness"]: g for g in data["groups"] if g["suite"] == "all"}
    harnesses = sorted({r["harness"] for r in data["coverage"]} | totals.keys())
    lines.extend(
        [
            "## Harness overview",
            "",
            "Differences are Dry minus Native, so a negative time or token difference means Dry "
            "used less. Totals cover comparable pairs where both modes passed and both values "
            "were available.",
            "",
            *_table(
                [_overview(h, totals.get(h, {}), data["settings"]) for h in harnesses]
            ),
            "## Metrics across suites",
            "",
        ]
    )
    for h, group in totals.items():
        lines.extend([f"### {_cell(h)}", "", *_metrics(group)])

    lines.extend(["## Suite summaries", ""])
    for g in data["groups"]:
        if g["suite"] == "all":
            continue
        lines.extend([f"### {_cell(g['harness'])} / {_cell(g['suite'])}", ""])
        lines.extend(
            _table(
                [
                    {
                        **_passes(g),
                        "Both passed": g["both_passed"],
                        "Native only": g["native_only"],
                        "Dry only": g["dry_only"],
                        "Both failed": g["both_failed"],
                        "Incomplete": g["incomplete"],
                    }
                ]
            )
        )
        lines.extend(_metrics(g))
        exclusions = [
            f"{mode.title()} {outcome.replace('_', ' ')} ({count})"
            for mode, counts in g["non_qualifying"].items()
            for outcome, count in sorted(counts.items())
        ]
        if exclusions:
            lines.extend(["Excluded from pass rates — " + ", ".join(exclusions), ""])

    pairs = defaultdict(dict)
    reruns = []
    for t in data["trials"]:
        if t["primary"]:
            section = pairs[t["harness"], t["suite"]]
            section.setdefault((t["campaign"], t.pair_id), {})[t["mode"]] = t
        else:
            reruns.append(
                {
                    "Campaign": t["campaign"],
                    "Harness": t["harness"],
                    "Suite": t["suite"],
                    "Task": t["task_id"],
                    "Mode": t["mode"],
                    "Attempt": t["attempt"],
                    "Outcome": t["outcome"],
                    "Reason": t["reason_code"],
                    "Time (s)": t["elapsed_s"],
                }
            )
    lines.extend(["## Primary trials", ""])
    for (h, suite), section in sorted(pairs.items()):
        lines.extend([f"### {_cell(h)} / {_cell(suite)}", ""])
        lines.extend(_table([_detail(pair) for pair in section.values()]))
    lines.extend(
        [
            "## Reruns",
            "",
            *_table(reruns),
            "## 判讀限制",
            "",
            "- 每題每模式只計一次嘗試，單題差異不能下結論。",
            "- 兩種模式都使用乾淨 profile，數字代表經由 Drydock 的影響，不代表相對日常設定的節省。",
            "- 結果只代表選定的題目，換一批題目，差異幅度可能不同。",
            "- 各家的模型和 effort 不同，不能跨家比較總量。",
            "- 快取讀取每多一輪對話就重複計算一次，計價通常也較低，所以快取、輸入與總量只供參考。",
            "- 時間總和易受少數長題影響，應與逐題結果一併判讀。",
        ]
    )
    return "\n".join(lines) + "\n"


def export_report(root: Path, names: list[str], fmt: str, output: Path | None) -> str:
    data = aggregate([CampaignStore(root, name).load_snapshot() for name in names])
    if fmt == "json":
        content = json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    elif fmt == "csv":
        content = render_csv(data)
    else:
        content = render_markdown(data)
    if output is None:
        return content
    try:
        path = output.parent.resolve(strict=True) / output.name
        root = root.resolve()
        relative = path.relative_to(root).parts if path.is_relative_to(root) else ()
        if (
            path.is_symlink()
            or path.is_relative_to(Path.home().resolve() / ".drydock-eval")
            or (
                len(relative) >= 2
                and relative[1] in {"plan.json", "pairs", ".write.lock"}
            )
        ):
            raise ExportError(
                "Unsafe report path. Avoid symlinks, credentials and campaign records."
            )
        atomic_replace_text(path, content)
    except OSError as exc:
        raise ExportError(
            "Cannot write report. Check the parent directory and permissions."
        ) from exc
    return f"{output}\n"
