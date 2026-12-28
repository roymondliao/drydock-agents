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
    root: Path,
    harness: str,
    source: str,
    *,
    peak: int = 1,
    slots: int = 2,
    containers: bool = False,
) -> Generator[None]:
    if type(peak) is not int or peak not in (1, 2) or slots not in (1, 2):
        raise ValueError("Invalid reservation")
    _ensure_private_dir(root)
    path = root / (uuid4().hex + ".json")
    with (root / "capacity.lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        try:
            active = [json.loads(p.read_text()) for p in root.glob("*.json")]
            if containers and _unleased(root, active):
                raise RuntimeError("Capacity unavailable or cleanup pending")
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


def _unleased(root, active):
    """Containers that no active lease accounts for, from any checkout."""
    labels = docker(
        "ps",
        "-a",
        "--filter",
        "label=drydock.smoke",
        "--format",
        '{{.Label "drydock.smoke"}}',
    ).splitlines()
    # A lease outlives its trials' folders, so a folder here means a counted trial.
    trials = root.parent / "trials"
    return [x for x in labels if not (active and x and (trials / x).is_dir())]


def exclusive(peak: int):
    """Hold the whole machine: synthetic checks run alone."""
    return reserve(
        store.RUN_ROOT / "leases",
        "smoke",
        "docker",
        peak=peak,
        slots=1,
        containers=True,
    )


def shared(harness: str):
    """Hold one of two trial slots. Batches of one harness share a login.

    A slot covers the task container and its network proxy, so the `peak` of the
    task list, which counts containers, is not the cost.
    """
    return reserve(store.RUN_ROOT / "leases", harness, harness, containers=True)


def neighbours(harness: str) -> set[str]:
    """Harnesses of the other batches holding a slot right now."""
    found = set()
    for path in (store.RUN_ROOT / "leases").glob("*.json"):
        try:
            found.add(json.loads(path.read_text())["harness"])
        except FileNotFoundError:
            pass  # Released while listing.
    return found - {harness}


def recover_smoke(cleanup):
    """Reclaim leases of dead owners, after their resources pass inspection.

    Trials are not tied to a lease, so nothing is touched while any owner lives.
    """
    leases = store.RUN_ROOT / "leases"
    _ensure_private_dir(leases)
    with (leases / "capacity.lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        paths = list(leases.glob("*.json"))
        for path in paths:
            try:
                os.kill(json.loads(path.read_text())["owner"], 0)
            except ProcessLookupError:
                continue
            raise RuntimeError("owner still alive")
        if paths:
            for root in (store.RUN_ROOT / "trials").glob("drydock-eval-*"):
                cleanup(root)
        for path in paths:
            path.unlink()
