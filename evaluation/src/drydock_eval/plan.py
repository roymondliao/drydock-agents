from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
import hashlib
import re
from typing import Any

from .manifest import validate_manifest

HARNESSES: tuple[str, ...] = ("claude", "codex", "agy")
MODES: tuple[str, ...] = ("native", "dry")
UNSTARTED_STATES: frozenset[str] = frozenset({"pending", "blocked", "deferred"})
_CAMPAIGN_RE = re.compile(r"^[A-Za-z0-9_-]+$")


@dataclass(frozen=True)
class PairSpec:
    pair_id: str
    suite: str
    task: str
    harness: str
    ordinal: int
    first_mode: str
    second_mode: str


@dataclass(frozen=True)
class TrialSpec:
    pair_id: str
    suite: str
    task: str
    harness: str
    mode: str
    ordinal: int
    order: int


def make_pair_id(
    campaign: str,
    suite: str,
    suite_version: str,
    task: str,
    harness: str,
) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", task).strip("-") or "task"
    payload = f"{campaign}\0{suite}\0{suite_version}\0{task}\0{harness}".encode("utf-8")
    digest = hashlib.sha256(payload).hexdigest()[:12]
    return f"{suite}-{slug}-{harness}-{digest}"


def _validate_filters(
    manifest: Mapping[str, Any],
    campaign: str,
    suite: str | None,
    task: str | None,
    harness: str | None,
) -> None:
    if not isinstance(campaign, str) or not _CAMPAIGN_RE.fullmatch(campaign):
        raise ValueError(f"invalid campaign name: {campaign!r}")
    if suite is not None and suite not in manifest.get("suites", {}):
        raise ValueError(f"unknown suite: {suite!r}")
    if task is not None:
        if suite is None:
            raise ValueError("task filter requires suite")
        if not isinstance(task, str) or not task.strip():
            raise ValueError(f"invalid task filter: {task!r}")
    if harness is not None and harness not in HARNESSES:
        raise ValueError(f"unknown harness: {harness!r}")


def _suite_version(manifest: Mapping[str, Any], suite: str) -> str:
    spec = manifest["suites"][suite]
    if spec["acquisition"] == "registry":
        return str(spec["revision"])
    return f"{spec['sha256']}:{spec['adapter_version']}"


def _expand_all(
    manifest: Mapping[str, Any],
    campaign: str,
) -> tuple[list[PairSpec], list[TrialSpec]]:
    validated = validate_manifest(manifest)
    pairs: list[PairSpec] = []
    trials: list[TrialSpec] = []
    order = 0

    for row in validated["tasks"]:
        suite = str(row["suite"])
        task = str(row["task"])
        ordinal = int(row["ordinal"])
        shift = (ordinal - 1) % len(HARNESSES)
        rotated = HARNESSES[shift:] + HARNESSES[:shift]
        first_mode, second_mode = (
            ("native", "dry") if ordinal % 2 == 1 else ("dry", "native")
        )
        suite_version = _suite_version(validated, suite)

        row_pairs = [
            PairSpec(
                pair_id=make_pair_id(campaign, suite, suite_version, task, h),
                suite=suite,
                task=task,
                harness=h,
                ordinal=ordinal,
                first_mode=first_mode,
                second_mode=second_mode,
            )
            for h in rotated
        ]
        pairs.extend(row_pairs)

        for mode in (first_mode, second_mode):
            for pair in row_pairs:
                order += 1
                trials.append(
                    TrialSpec(
                        pair_id=pair.pair_id,
                        suite=pair.suite,
                        task=pair.task,
                        harness=pair.harness,
                        mode=mode,
                        ordinal=pair.ordinal,
                        order=order,
                    )
                )

    return pairs, trials


def _matches(
    item: PairSpec | TrialSpec,
    suite: str | None,
    task: str | None,
    harness: str | None,
) -> bool:
    if suite is not None and item.suite != suite:
        return False
    if task is not None and item.task != task:
        return False
    if harness is not None and item.harness != harness:
        return False
    return True


def expand_pairs(
    manifest: Mapping[str, Any],
    campaign: str,
    suite: str | None = None,
    task: str | None = None,
    harness: str | None = None,
) -> list[PairSpec]:
    _validate_filters(manifest, campaign, suite, task, harness)
    pairs, _ = _expand_all(manifest, campaign)
    selected = [p for p in pairs if _matches(p, suite, task, harness)]
    if not selected:
        raise ValueError("empty selection")
    return selected


def expand(
    manifest: Mapping[str, Any],
    campaign: str,
    suite: str | None = None,
    task: str | None = None,
    harness: str | None = None,
) -> list[TrialSpec]:
    _validate_filters(manifest, campaign, suite, task, harness)
    _, trials = _expand_all(manifest, campaign)
    selected = [t for t in trials if _matches(t, suite, task, harness)]
    if not selected:
        raise ValueError("empty selection")
    return selected


def _record_state(record: Mapping[str, Any]) -> str:
    for key in ("status", "outcome", "stage"):
        value = record.get(key)
        if isinstance(value, str) and value:
            return value
    return "started"


def summarize(
    trials: Sequence[TrialSpec],
    records: Iterable[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    states: dict[tuple[str, str], str] = {}
    for record in records or ():
        pair_id = record.get("pair_id")
        mode = record.get("mode")
        if not isinstance(pair_id, str) or not pair_id:
            raise ValueError(f"record missing pair_id: {record!r}")
        if not isinstance(mode, str) or mode not in MODES:
            raise ValueError(f"record has invalid mode: {mode!r}")

        key = (pair_id, mode)
        state = _record_state(record)
        prev = states.get(key)
        if prev is None or prev in UNSTARTED_STATES:
            states[key] = state

    by_mode: dict[str, dict[str, int]] = {mode: {} for mode in MODES}
    pair_map: dict[str, dict[str, Any]] = {}
    tasks: set[tuple[str, str]] = set()
    started = 0

    for trial in trials:
        tasks.add((trial.suite, trial.task))
        state = states.get((trial.pair_id, trial.mode), "pending")
        if state not in UNSTARTED_STATES:
            started += 1

        mode_counts = by_mode[trial.mode]
        mode_counts[state] = mode_counts.get(state, 0) + 1

        entry = pair_map.get(trial.pair_id)
        if entry is None:
            entry = {
                "pair_id": trial.pair_id,
                "suite": trial.suite,
                "task": trial.task,
                "harness": trial.harness,
                "ordinal": trial.ordinal,
                "native": "unselected",
                "dry": "unselected",
            }
            pair_map[trial.pair_id] = entry
        entry[trial.mode] = state

    total = len(trials)
    remaining = total - started
    return {
        "tasks": len(tasks),
        "pairs": len(pair_map),
        "trials": total,
        "started": started,
        "pending_check": remaining,
        "max_new_trials": remaining,
        "ready": False,
        "by_mode": by_mode,
        "pair_states": list(pair_map.values()),
    }
