from __future__ import annotations
import asyncio
from time import monotonic
from itertools import groupby
from .plan import TrialSpec
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
import heapq
from typing import Any

ExecuteFn = Callable[[Any], Awaitable["ExecResult | str | None"]]


@dataclass(frozen=True)
class ExecResult:
    status: str = "completed"
    cooldown: float = 0.0
    residual: bool = False
    reason: str = ""


@dataclass(frozen=True)
class TrialRecord:
    trial: Any
    status: str
    started_at: float | None = None
    ended_at: float | None = None
    waited: float = 0.0
    attempts: int = 0
    reason: str = ""


def trial_key(trial: Any) -> str:
    return f"{trial.pair_id}:{trial.mode}"


class SimClock:
    def __init__(self) -> None:
        self.now, self._seq = 0.0, 0
        self._q: list[tuple[float, int, asyncio.Future[None]]] = []

    async def sleep(self, dt: float) -> None:
        if dt > 0:
            fut = asyncio.get_running_loop().create_future()
            self._seq += 1
            heapq.heappush(self._q, (self.now + dt, self._seq, fut))
            await fut

    def step(self, limit: float | None = None) -> bool:
        while self._q and self._q[0][2].done():
            heapq.heappop(self._q)
        if not self._q and limit is None:
            return False
        t = min(x for x in (limit, self._q[0][0] if self._q else None) if x is not None)
        self.now = max(self.now, t)
        while self._q and self._q[0][0] <= self.now:
            if not (fut := heapq.heappop(self._q)[2]).done():
                fut.set_result(None)
        return True


async def _run(execute: ExecuteFn, trial: Any) -> ExecResult:
    try:
        res = await execute(trial)
    except ValueError, OSError:
        raise
    except Exception as exc:
        return ExecResult("unknown", reason=type(exc).__name__)
    return (
        ExecResult()
        if res is None
        else (ExecResult(res) if isinstance(res, str) else res)
    )


async def schedule(
    trials: Sequence[TrialSpec],
    execute: ExecuteFn,
    *,
    clock: SimClock | None = None,
    max_slots: int = 2,
    sources: Mapping[str, str] | None = None,
    slot_costs: Mapping[str, int | None] | None = None,
    prior_states: Mapping[str, str] | None = None,
) -> list[TrialRecord]:
    if max_slots not in (1, 2) or len(set(map(trial_key, trials))) != len(trials):
        raise ValueError("Invalid capacity or duplicate trial")

    def now() -> float:
        return clock.now if clock else monotonic()

    def source(t):
        return (sources or {}).get(t.harness, t.harness)

    def cost(t):
        costs = slot_costs or {}
        return costs.get(trial_key(t), costs.get(t.harness, 1))

    recs: dict[TrialSpec, TrialRecord] = {}
    cooldown: dict[str, float] = {}
    stopped = False
    for _, group in groupby(trials, lambda t: (t.suite, t.task)):
        pending = list(group)
        started = now()
        running: dict[asyncio.Task[ExecResult], tuple[TrialSpec, float, int]] = {}
        try:
            while pending or running:
                for t in pending.copy():
                    prior = (prior_states or {}).get(trial_key(t))
                    c = cost(t)
                    if prior and prior not in ("pending", "deferred", "blocked"):
                        recs[t] = TrialRecord(
                            t,
                            "unknown"
                            if prior in ("unknown", "dispatching", "running")
                            else "skipped",
                        )
                    elif stopped or c not in (1, 2):
                        recs[t] = TrialRecord(
                            t, "blocked", reason="cleanup" if stopped else "capacity"
                        )
                    elif any(
                        x.pair_id == t.pair_id
                        and r.status in ("unknown", "blocked", "deferred")
                        for x, r in recs.items()
                    ):
                        recs[t] = TrialRecord(t, "deferred", reason="predecessor")
                    elif any(
                        x.pair_id == t.pair_id for x in pending[: pending.index(t)]
                    ):
                        continue
                    elif (
                        cooldown.get(source(t), 0) > now() or len(running) >= max_slots
                    ):
                        continue
                    elif sum(n for _, _, n in running.values()) + c > 2 or any(
                        x.harness == t.harness or source(x) == source(t)
                        for x, _, _ in running.values()
                    ):
                        continue
                    else:
                        running[asyncio.create_task(_run(execute, t))] = (t, now(), c)
                    pending.remove(t)
                if not running:
                    for t in pending:
                        recs[t] = TrialRecord(t, "deferred", reason="rate_limited")
                    break
                await asyncio.sleep(0)
                if not any(f.done() for f in running):
                    if clock and clock.step():
                        await asyncio.sleep(0)
                    else:
                        await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
                for f in list(running):
                    if f.done():
                        t, start, _cost = running.pop(f)
                        result = f.result()
                        if result.status == "rate_limited":
                            cooldown[source(t)] = (
                                now() + result.cooldown
                                if result.cooldown > 0
                                else float("inf")
                            )
                        stopped |= result.residual
                        recs[t] = TrialRecord(
                            t,
                            result.status,
                            start,
                            now(),
                            start - started,
                            1,
                            result.reason,
                        )
        finally:
            for f in running:
                f.cancel()
            await asyncio.gather(*running, return_exceptions=True)
    return [recs[t] for t in trials]
