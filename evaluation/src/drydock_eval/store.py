"""Atomic, locked campaign storage under .eval-run/results/<campaign>/."""

from __future__ import annotations

import fcntl
import json
import os
import re
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from drydock_eval.measure import (
    MODES,
    RUN_KINDS,
    SCHEMA_VERSION,
    TrialResult,
    sanitize_value,
)

RUN_ROOT = Path(__file__).resolve().parents[2] / ".eval-run"

_CAMPAIGN_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


class StoreError(ValueError):
    """Raised when campaign storage is missing, locked, invalid, or conflicting."""


def validate_campaign(campaign: str) -> str:
    if not _CAMPAIGN_RE.fullmatch(campaign):
        raise StoreError(
            f"Invalid campaign name {campaign!r}; use only ASCII letters, digits, '_' or '-'."
        )
    return campaign


def validate_segment(value: str, label: str) -> str:
    if value in {".", ".."} or not _SEGMENT_RE.fullmatch(value):
        raise StoreError(f"Invalid {label}: {value!r}")
    return value


def _ensure_private_dir(path: Path) -> None:
    if path.resolve().is_relative_to(Path.home().resolve() / ".drydock-eval"):
        raise StoreError("Refusing to write in credential directory")
    if RUN_ROOT in path.parents:
        _ensure_private_dir(RUN_ROOT)
    if path.is_symlink():
        raise StoreError("Refusing linked storage directory")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path, 0o700)


def _atomic_write_text(path: Path, text: str) -> None:
    _ensure_private_dir(path.parent)
    atomic_replace_text(path, text)


def atomic_replace_text(path: Path, text: str) -> None:
    """Replace a file without creating or chmodding its parent."""
    tmp_path: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    # The order of manifest suite keys defines the task order.
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    _atomic_write_text(path, text)


def _read_json(path: Path) -> dict[str, Any]:
    if path.is_symlink():
        raise StoreError("Refusing linked record")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise StoreError(f"Failed to read JSON {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise StoreError(f"Expected JSON object in {path}")
    return data


RETRYABLE = ("rate_limited", "login_unavailable")


@dataclass(frozen=True)
class CampaignSnapshot:
    """Validated, read-only snapshot of a campaign's persisted files."""

    campaign: str
    run_kind: str
    slots: int
    plan: dict[str, Any]
    pairs: dict[str, dict[str, Any]]
    results: list[TrialResult]

    def primary_results(self) -> list[TrialResult]:
        chosen: dict[tuple[str, str], TrialResult] = {}
        for result in sorted(self.results, key=lambda r: r.attempt):
            key = result.pair_id, result.mode
            if key not in chosen or chosen[key].reason_code in RETRYABLE:
                chosen[key] = result
        return list(chosen.values())


class CampaignStore:
    """Manages campaign data with private directories, locks, and atomic writes."""

    def __init__(self, results_root: Path, campaign: str) -> None:
        self.results_root = results_root
        self.campaign = validate_campaign(campaign)
        self.campaign_dir = results_root / self.campaign
        if self.campaign_dir.is_symlink() or results_root.is_symlink():
            raise StoreError("Refusing linked campaign directory")

    @property
    def plan_path(self) -> Path:
        return self.campaign_dir / "plan.json"

    @property
    def report_path(self) -> Path:
        return self.campaign_dir / "report.md"

    def pair_path(self, pair_id: str) -> Path:
        safe_id = validate_segment(pair_id, "pair_id")
        return self.campaign_dir / "pairs" / safe_id / "pair.json"

    def result_path(self, pair_id: str, mode: str, attempt: int) -> Path:
        safe_id = validate_segment(pair_id, "pair_id")
        if mode not in MODES:
            raise StoreError(f"Invalid mode: {mode!r}")
        if attempt < 1:
            raise StoreError(f"Attempt must be >= 1, got {attempt}")
        return self.campaign_dir / "pairs" / safe_id / mode / f"{attempt}.json"

    def exists(self) -> bool:
        return self.plan_path.is_file()

    @contextmanager
    def write_lock(self) -> Generator[None]:
        _ensure_private_dir(self.campaign_dir)
        lock_file = self.campaign_dir / ".write.lock"
        fd = os.open(lock_file, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise StoreError(
                    f"Campaign {self.campaign!r} is locked by another writer."
                ) from exc
            yield
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    def save_plan(self, plan: dict[str, Any]) -> Path:
        if plan.get("schema_version") != SCHEMA_VERSION:
            raise StoreError(
                f"Unsupported plan schema_version: {plan.get('schema_version')!r}"
            )
        if plan.get("campaign") != self.campaign:
            raise StoreError("Plan campaign does not match store campaign")
        if plan.get("run_kind") not in RUN_KINDS:
            raise StoreError(f"Unsupported run_kind: {plan.get('run_kind')!r}")
        _atomic_write_json(self.plan_path, sanitize_value(plan))
        return self.plan_path

    def save_pair(self, pair_id: str, pair: dict[str, Any]) -> Path:
        if pair.get("schema_version") != SCHEMA_VERSION:
            raise StoreError(
                f"Unsupported pair schema_version: {pair.get('schema_version')!r}"
            )
        if pair.get("campaign") != self.campaign or pair.get("pair_id") != pair_id:
            raise StoreError("Pair metadata does not match target path")
        path = self.pair_path(pair_id)
        _atomic_write_json(path, sanitize_value(pair))
        return path

    def save_result(self, result: TrialResult) -> Path:
        if result.campaign != self.campaign:
            raise StoreError("TrialResult campaign does not match store campaign")
        path = self.result_path(result.pair_id, result.mode, result.attempt)
        if path.exists():
            raise StoreError("Attempt already recorded")
        _atomic_write_json(path, result.to_dict())
        return path

    def write_report(self, markdown: str) -> Path:
        _atomic_write_text(self.report_path, markdown)
        return self.report_path

    def load_snapshot(self) -> CampaignSnapshot:
        if not self.plan_path.is_file():
            raise StoreError(
                f"Campaign {self.campaign!r} not found at {self.campaign_dir}"
            )
        plan = _read_json(self.plan_path)
        if plan.get("schema_version") != SCHEMA_VERSION:
            raise StoreError(
                f"Unknown schema_version in plan.json: {plan.get('schema_version')!r}"
            )
        if plan.get("campaign") != self.campaign:
            raise StoreError("Conflicting campaign name in plan.json")
        run_kind = str(plan.get("run_kind", ""))
        if run_kind not in RUN_KINDS:
            raise StoreError(f"Unknown run_kind in plan.json: {run_kind!r}")
        slots = int(plan.get("slots", 2))
        if slots not in (1, 2):
            raise StoreError("Invalid capacity")
        if "manifest_sha256" in plan:
            from .manifest import MANIFEST_SHA256, load_manifest

            if (
                plan["manifest_sha256"] != MANIFEST_SHA256
                or plan.get("manifest") != load_manifest()
            ):
                raise StoreError("Frozen task list mismatch")

        pairs: dict[str, dict[str, Any]] = {}
        results: list[TrialResult] = []
        pairs_root = self.campaign_dir / "pairs"
        if pairs_root.is_dir():
            for pair_dir in sorted(p for p in pairs_root.iterdir() if p.is_dir()):
                pair_id = validate_segment(pair_dir.name, "pair_id")
                if pair_dir.is_symlink() or pairs_root.is_symlink():
                    raise StoreError("Invalid pair directory")
                pair_file = pair_dir / "pair.json"
                if pair_file.is_file():
                    pair_data = _read_json(pair_file)
                    if pair_data.get("schema_version") != SCHEMA_VERSION:
                        raise StoreError(
                            f"Unknown schema_version in {pair_file}: {pair_data.get('schema_version')!r}"
                        )
                    if (
                        pair_data.get("campaign") != self.campaign
                        or pair_data.get("pair_id") != pair_id
                    ):
                        raise StoreError(f"Conflicting pair metadata in {pair_file}")
                    pairs[pair_id] = pair_data

                for mode_dir in sorted(p for p in pair_dir.iterdir() if p.is_dir()):
                    if mode_dir.is_symlink() or (
                        "manifest" in plan and pair_id not in pairs
                    ):
                        raise StoreError("Missing or linked pair")
                    mode = mode_dir.name
                    if mode not in MODES:
                        raise StoreError(f"Unexpected mode directory: {mode_dir}")
                    for res_file in sorted(mode_dir.glob("*.json")):
                        try:
                            attempt = int(res_file.stem)
                        except ValueError as exc:
                            raise StoreError(
                                f"Invalid attempt filename: {res_file}"
                            ) from exc
                        raw = _read_json(res_file)
                        try:
                            result = TrialResult.from_dict(raw)
                        except (KeyError, ValueError, TypeError) as exc:
                            raise StoreError(
                                f"Invalid result record {res_file}: {exc}"
                            ) from exc
                        if (
                            result.campaign != self.campaign
                            or result.pair_id != pair_id
                            or result.mode != mode
                            or result.attempt != attempt
                        ):
                            raise StoreError(
                                f"Conflicting record identity in {res_file}"
                            )
                        if result.run_kind != run_kind:
                            raise StoreError(
                                f"Conflicting run_kind in {res_file}: "
                                f"{result.run_kind!r} != {run_kind!r}"
                            )
                        if attempt < 1 or res_file.stem != str(attempt):
                            raise StoreError("Invalid attempt identity")
                        if pair_id in pairs and any(
                            pairs[pair_id].get(k) != getattr(result, k)
                            for k in (
                                "suite",
                                "task_id",
                                "ordinal",
                                "harness",
                                "fingerprint",
                            )
                        ):
                            raise StoreError("Result differs from pinned pair")
                        results.append(result)

        results.sort(
            key=lambda r: (
                r.suite,
                r.ordinal,
                r.harness,
                r.pair_id,
                0 if r.mode == "native" else 1,
                r.attempt,
            )
        )
        return CampaignSnapshot(
            campaign=self.campaign,
            run_kind=run_kind,
            slots=slots,
            plan=plan,
            pairs=pairs,
            results=results,
        )
