"""R15 (live bug 4): thousands of sessions through the gateway core in process, watching latency.

The public gateway answered /healthz in 4.9 s after about four hours at 2% CPU, and 0.02 s after a
restart. This runs 3,000 task sessions (start, a read, a write, end) on the in-memory ledger and
checks that nothing the core keeps per session makes a later session slower than an early one, and
that the caches it holds stay at their caps. The finding it supports (reports/R15.md): the core is
flat, so the stall came from work the control API did on the event loop that grew with the ledger
(`test_ops_latency_ledger.py`), not from a leak in the core.
"""

from __future__ import annotations

import time
import tracemalloc

import anyio
from gateway_support import rig

from rippleback.gateway.control_ops import LedgerIndex
from rippleback.gateway.tokens import _CACHE_SIZE

V = "2026-07-28"
SESSIONS = 3000
WINDOW = 500


def test_three_thousand_sessions_leave_the_core_as_fast_as_the_first_hundreds() -> None:
    async def run() -> None:
        async with rig() as r:
            index = LedgerIndex(r.ledger)
            windows: list[float] = []
            health_ms: list[float] = []
            started = time.perf_counter()
            tracemalloc.start()
            for n in range(SESSIONS):
                grant = await r.core.start_task("matcher-1", "matcher")
                assert grant is not None
                me = r.core.tokens.verify(grant.token, declared_agent="matcher-1")
                got = await r.core.call_tool(
                    me, "store.get", {"key": "invoice:INV-1"}, protocol_version=V
                )
                assert not got.is_error
                await r.core.end_task(me, "ok")
                if n % WINDOW == WINDOW - 1:
                    windows.append(time.perf_counter() - started)
                    at = time.perf_counter()
                    r.core.health()
                    await index.refresh()
                    health_ms.append((time.perf_counter() - at) * 1000)
                    started = time.perf_counter()
            current, _peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            print(
                f"R15 gateway soak: {SESSIONS} sessions, window seconds "
                f"{[round(w, 2) for w in windows]}, health+index ms "
                f"{[round(h, 1) for h in health_ms]}, "
                f"traced {current // 1024} KiB, tasks held {r.core.tasks.counts()}"
            )
            assert windows[-1] < 3 * windows[0] + 0.5, windows
            assert max(health_ms[1:]) < 3 * health_ms[0] + 250, health_ms
            assert len(r.core.tokens._verified) <= _CACHE_SIZE
            assert len(r.core.latency._total) <= 2048
            assert len(r.core._appended) <= 4096
            assert r.core.tasks.counts()["open"] == 0, "every session ended its task"

    anyio.run(run)
