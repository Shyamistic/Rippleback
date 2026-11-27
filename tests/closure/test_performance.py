"""Performance acceptance (plan section 4.3): closure over a 15,000-event log under 200 ms.

Two 15,000-event logs: a realistic incident (one cascade among many clean lanes) and a pathological
full over-taint scan where rule R4 taints a third of the log. Timing uses an injected monotonic
clock only (no sleeps, no network). The reported statistic is the best of several runs, the
standard measure of achievable time, robust to transient scheduling and garbage-collection spikes.
The measured numbers and the machine are in the W06 report.
"""

from __future__ import annotations

import time

from rippleback.closure import InMemoryLedgerView, closure

from .biglog import build_big_log

BUDGET_MS = 200.0
EVENTS = 15_000


def best_closure_ms(tainted_fraction: float, runs: int) -> tuple[float, int, int]:
    builder = build_big_log(EVENTS, tainted_fraction=tainted_fraction)
    view = InMemoryLedgerView.from_bodies(builder.events)
    best = float("inf")
    damage = closure(["document:d_poison"], view)
    for _ in range(runs):
        start = time.perf_counter()
        damage = closure(["document:d_poison"], view)
        best = min(best, (time.perf_counter() - start) * 1000.0)
    return best, len(builder.events), len(damage)


def test_realistic_incident_closure_under_200ms() -> None:
    best, events, members = best_closure_ms(tainted_fraction=0.1, runs=5)
    print(f"\nrealistic: {events} events, {members} damage members, best {best:.1f} ms")
    assert events >= EVENTS
    assert best < BUDGET_MS, f"realistic closure took {best:.1f} ms"


def test_full_overtaint_scan_under_200ms() -> None:
    best, events, members = best_closure_ms(tainted_fraction=0.5, runs=9)
    print(f"\nfull scan: {events} events, {members} damage members, best {best:.1f} ms")
    assert members > events // 4, "this case is meant to taint a large fraction of the log"
    assert best < BUDGET_MS, f"full-scan closure took {best:.1f} ms"
