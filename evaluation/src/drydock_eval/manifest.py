from collections.abc import Mapping
import hashlib
import json
from pathlib import Path
from typing import Any

MANIFEST_SCHEMA = 1
MANIFEST_SHA256 = "ebbd292f29204efbc81258996ebee6e0ec3c2bb5126ea1ed02d216aa5b39a1f0"
MANIFEST_PATH = Path(__file__).resolve().parents[2] / "manifests" / "v1.json"
SUITES: tuple[str, ...] = ("terminal", "humaneval")
_REQUIRED_STR_FIELDS: tuple[str, ...] = (
    "task",
    "revision",
    "source_sha256",
    "verifier_sha256",
)


def validate_manifest(data: Mapping[str, Any]) -> dict[str, Any]:
    if data.get("schema") != MANIFEST_SCHEMA:
        raise ValueError(f"unsupported manifest schema: {data.get('schema')!r}")

    tasks = data.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        raise ValueError("manifest tasks must be a non-empty list")

    seen_ids: set[str] = set()
    suite_index = 0
    next_ordinal: dict[str, int] = {suite: 1 for suite in SUITES}

    for row in tasks:
        if not isinstance(row, Mapping):
            raise ValueError("each task entry must be an object")

        suite = row.get("suite")
        if not isinstance(suite, str) or suite not in SUITES:
            raise ValueError(f"unknown suite: {suite!r}")

        idx = SUITES.index(suite)
        if idx < suite_index:
            raise ValueError(f"out-of-order suite: {suite!r}")
        suite_index = idx

        ordinal = row.get("ordinal")
        if isinstance(ordinal, bool) or not isinstance(ordinal, int):
            raise ValueError(f"invalid ordinal: {ordinal!r}")
        if ordinal != next_ordinal[suite]:
            raise ValueError(
                f"out-of-order ordinal for {suite}: expected {next_ordinal[suite]}, got {ordinal}"
            )
        next_ordinal[suite] += 1

        for field in _REQUIRED_STR_FIELDS:
            value = row.get(field)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"missing or invalid {field!r} in {suite} #{ordinal}")

        task_id = str(row["task"])
        if task_id in seen_ids:
            raise ValueError(f"duplicate task id: {task_id!r}")
        seen_ids.add(task_id)

    return dict(data)


def load_manifest(
    path: Path | str | None = None,
    *,
    expected_sha256: str | None = MANIFEST_SHA256,
) -> dict[str, Any]:
    target = MANIFEST_PATH if path is None else Path(path)
    raw = target.read_bytes()
    actual_sha256 = hashlib.sha256(raw).hexdigest()
    if expected_sha256 is not None and actual_sha256 != expected_sha256:
        raise ValueError(
            f"manifest sha256 mismatch: expected {expected_sha256}, got {actual_sha256}"
        )

    parsed = json.loads(raw.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError("manifest root must be a JSON object")
    return validate_manifest(parsed)
