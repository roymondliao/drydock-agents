"""Persistent local reservations. A crashed owner never frees a slot implicitly."""

from collections.abc import Generator
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
from uuid import uuid4
from .store import _atomic_write_json, _ensure_private_dir


@contextmanager
def reserve(
    root: Path, harness: str, source: str, *, peak: int = 1, slots: int = 2
) -> Generator[None]:
    if peak not in (1, 2) or slots not in (1, 2):
        raise ValueError("Invalid reservation")
    _ensure_private_dir(root)
    path = root / (uuid4().hex + ".json")
    with (root / "capacity.lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        try:
            active = [json.loads(p.read_text()) for p in root.glob("*.json")]
            cost = 2 if slots == 1 else peak
            if sum(r["cost"] for r in active) + cost > 2 or any(
                r["harness"] == harness or r["source"] == source for r in active
            ):
                raise RuntimeError("Capacity unavailable or cleanup pending")
            _atomic_write_json(
                path, dict(owner=os.getpid(), cost=cost, harness=harness, source=source)
            )
        finally:
            fcntl.flock(guard, fcntl.LOCK_UN)
        yield
        # Retain the lease on exception until orphaned resources have been checked.
        fcntl.flock(guard, fcntl.LOCK_EX)
        path.unlink()
