"""Persistent local reservations. A crashed owner never frees a slot implicitly."""

from collections.abc import Generator
from contextlib import contextmanager
import fcntl
import json
import os
import subprocess
from pathlib import Path
from uuid import uuid4
from . import store
from .store import _atomic_write_json, _ensure_private_dir


@contextmanager
def reserve(
    root: Path, harness: str, source: str, *, peak: int = 1, slots: int = 2
) -> Generator[None]:
    if type(peak) is not int or peak not in (1, 2) or slots not in (1, 2):
        raise ValueError("Invalid reservation")
    _ensure_private_dir(root)
    path = root / (uuid4().hex + ".json")
    with (root / "capacity.lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        try:
            if source == "docker" and docker(
                "ps", "-aq", "--filter", "label=drydock.smoke"
            ):
                raise RuntimeError("Capacity unavailable or cleanup pending")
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


def docker(*args: str) -> str:
    return subprocess.check_output(["docker", *args], text=True, timeout=90).strip()


def exclusive(peak: int):
    return reserve(store.RUN_ROOT / "leases", "smoke", "docker", peak=peak, slots=1)


def recover_smoke(cleanup):
    """Reclaim only a dead smoke owner's lease, after its resources pass inspection."""
    leases = store.RUN_ROOT / "leases"
    _ensure_private_dir(leases)
    with (leases / "capacity.lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        for path in leases.glob("*.json"):
            lease = json.loads(path.read_text())
            if lease["harness"] != "smoke" or lease["source"] != "docker":
                raise RuntimeError("unrelated reservation")
            try:
                os.kill(lease["owner"], 0)
            except ProcessLookupError:
                for root in (store.RUN_ROOT / "trials").glob("drydock-eval-*"):
                    cleanup(root)
                path.unlink()
            else:
                raise RuntimeError("owner still alive")
