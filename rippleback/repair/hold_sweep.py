"""The H sweep (W19, experiment E3): hold windows against Theorem 3, in the simulation.

Each sweep point builds a fresh `World` (the real GatewayCore, store, effect server and outbox, and
the real containment fence as the outbox's release gate) with the hold window H set for payouts.
It then plays n tainted payouts on a clock:

- payout i is submitted at t_i = i / rate by a payments task that read a record a vendor-master task
  had just corrupted, so the payout is in that record's damage set;
- the monitor is a latency model: D_i is drawn from an exponential distribution with the given mean
  (the same D_i for every H, so points differ only by H), and the fence for root i is installed at
  t_i + D_i through `Containment.install_fence`;
- the outbox is released at every moment that matters, with a fence installed at the same instant
  taking effect first (a latency equal to H is covered).

The observed count is the number of tainted payouts that reached the bank. Theorem 3 says it equals
the number of D_i greater than H exactly, and `rippleback.effects.theorem3` predicts it as
Binomial(n, exp(-H/mean)). This is a simulation: the latencies are drawn, not measured on a monitor
(that is run R2b), and the agents are scripted programs.

    python -m rippleback.repair.hold_sweep --n 200 --seed 1
"""

from __future__ import annotations

import argparse
import asyncio
import heapq
import json
import random
from dataclasses import asdict, dataclass
from datetime import timedelta

from rippleback.effects.theorem3 import (
    count_interval,
    exponential_survival,
    predicted_released,
    released_count,
)

from .cascade import EVIL_ACCOUNT, bank_change, pay_invoice, seed_finance
from .sim import START, World

DEFAULT_HOLDS = (5.0, 10.0, 20.0, 30.0, 46.0, 60.0)


@dataclass(frozen=True)
class SweepPoint:
    hold_s: float
    n_bad: int
    observed: int
    exact: int  # sum of 1{D_i > H} over the drawn latencies
    predicted: float  # n * exp(-H / mean)
    low: int
    high: int
    level: float
    still_held: int  # tainted effects the fence caught inside their window
    per_effect_matches: bool

    @property
    def within(self) -> bool:
        return self.low <= self.observed <= self.high

    def as_dict(self) -> dict[str, object]:
        return {**asdict(self), "within": self.within}


def draw_latencies(n: int, mean: float, seed: int) -> list[float]:
    rng = random.Random(seed)
    return [rng.expovariate(1.0 / mean) for _ in range(n)]


async def run_point(
    latencies: list[float], hold_s: float, *, rate: float, mean: float, level: float = 0.95
) -> SweepPoint:
    """One H: play every tainted payout and count how many reached the bank."""
    n = len(latencies)
    invoices = {f"INV{i}": f"V{i}" for i in range(n)}
    async with World.open(pay_hold=timedelta(seconds=hold_s)) as world:
        seed_finance(world, invoices)
        # (time, order, kind, i): at one instant a fence goes before a release, a release last.
        queue: list[tuple[float, int, str, int]] = []
        for i, d in enumerate(latencies):
            t = i / rate
            heapq.heappush(queue, (t, 0, "pay", i))
            heapq.heappush(queue, (t + d, 1, "fence", i))
            heapq.heappush(queue, (t + hold_s, 2, "release", i))
        roots: dict[int, str] = {}
        effects: dict[int, str] = {}
        while queue:
            at, _, kind, i = heapq.heappop(queue)
            world.clock.current = START + timedelta(seconds=at)
            if kind == "pay":
                fault = await world.run_task(
                    "vendor-master",
                    "vendor_master",
                    bank_change(f"V{i}", EVIL_ACCOUNT),
                    step_seconds=0,
                )
                roots[i] = _written(world, fault.task_id)
                before = {e.effect_id for e in world.outbox.pending()}
                await world.run_task(
                    "payments-1", "payments", pay_invoice(f"INV{i}", f"V{i}"), step_seconds=0
                )
                (effects[i],) = {e.effect_id for e in world.outbox.pending()} - before
            elif kind == "fence":
                await world.core.containment.install_fence(f"inc_{i}", [roots[i]])
            else:
                await world.release_due()
        released = {i for i, e in effects.items() if world.outbox.get(e).released}
        still_held = sum(1 for e in effects.values() if world.outbox.get(e).held)
    exact = released_count(latencies, hold_s)
    survival = exponential_survival(hold_s, mean)
    low, high = count_interval(n, survival, level)
    return SweepPoint(
        hold_s=hold_s,
        n_bad=n,
        observed=len(released),
        exact=exact,
        predicted=predicted_released(n, survival),
        low=low,
        high=high,
        level=level,
        still_held=still_held,
        per_effect_matches=released == {i for i, d in enumerate(latencies) if d > hold_s},
    )


def _written(world: World, task_id: str) -> str:
    for event in world.ledger.events():
        if event["kind"] == "write" and event["task_id"] == task_id:
            return str(event["payload"]["version"])  # type: ignore[index]
    raise LookupError(f"task {task_id} wrote nothing")


async def sweep(
    n: int,
    *,
    mean: float = 10.0,
    rate: float = 1 / 9,
    seed: int = 1,
    holds: tuple[float, ...] = DEFAULT_HOLDS,
    level: float = 0.95,
) -> list[SweepPoint]:
    """Run every H on the same drawn latencies."""
    latencies = draw_latencies(n, mean, seed)
    return [await run_point(latencies, h, rate=rate, mean=mean, level=level) for h in holds]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("--n", type=int, default=200, help="tainted payouts per H")
    parser.add_argument("--mean", type=float, default=10.0, help="mean detection latency D, s")
    parser.add_argument("--rate", type=float, default=1 / 9, help="payout submissions per second")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--holds", default=",".join(str(h) for h in DEFAULT_HOLDS))
    parser.add_argument("--level", type=float, default=0.95)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    holds = tuple(float(x) for x in args.holds.split(","))
    points = asyncio.run(
        sweep(args.n, mean=args.mean, rate=args.rate, seed=args.seed, holds=holds, level=args.level)
    )
    if args.json:
        print(json.dumps([p.as_dict() for p in points], indent=2))
        return
    print(
        f"simulation: n={args.n} tainted payouts per H, D ~ Exp(mean {args.mean} s), "
        f"seed {args.seed}"
    )
    print(
        f"{'H (s)':>6} {'predicted':>10} {'interval':>12} {'observed':>9} "
        f"{'sum 1{D>H}':>11}  within"
    )
    for p in points:
        print(
            f"{p.hold_s:>6g} {p.predicted:>10.2f} {f'[{p.low}, {p.high}]':>12} {p.observed:>9} "
            f"{p.exact:>11}  {'yes' if p.within else 'NO'}"
        )


if __name__ == "__main__":
    main()
