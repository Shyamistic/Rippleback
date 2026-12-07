"""R15 (live bug 4): thousands of judge sessions through the ops server in process.

The ops server keeps a record per session, and another per task, job and incident a session owns.
Before R15 none of it was ever dropped, so the registry (and every pass over it) grew with each
visitor for as long as the process ran. This sends 5,000 distinct sessions over 20 hours of
simulated time (a fake clock, so nothing sleeps), each with a few calls, and checks that the
registry stays small, calls stay as fast late as early, and a session still gets its limits.
"""

from __future__ import annotations

import time

import anyio
from opshelp import serving
from test_ops_simulation import _server

SESSIONS = 5000
STEP_S = 14.4  # 5,000 sessions over 20 hours


def test_five_thousand_sessions_do_not_grow_the_registry_or_slow_the_server() -> None:
    async def main() -> None:
        clock = {"t": 0.0}
        server = _server()
        server._now = lambda: clock["t"]
        async with serving(server):
            early: list[float] = []
            late: list[float] = []
            for n in range(SESSIONS):
                clock["t"] += STEP_S
                session = f"visitor-{n}"
                started = time.perf_counter()
                for tool in ("list_agents", "get_system_health", "get_alerts"):
                    result = await server.call(tool, {}, None, session)
                    assert not result.is_error, (tool, result.structured_content)
                took = (time.perf_counter() - started) * 1000
                if n < 300:
                    early.append(took)
                elif n >= SESSIONS - 300:
                    late.append(took)
            kept = len(server.sessions._sessions)
            owners = len(server.sessions._owner)
            mean_early, mean_late = sum(early) / len(early), sum(late) / len(late)
            print(
                f"R15 ops soak: {SESSIONS} sessions, registry holds {kept} sessions and "
                f"{owners} owned ids, mean ms per session early {mean_early:.1f} "
                f"late {mean_late:.1f}"
            )
            # An hour of the newest visitors is 250 sessions; pruning runs every 256 calls.
            assert kept < 700, kept
            assert owners < 700, owners
            assert mean_late < 3 * mean_early + 25, (mean_early, mean_late)

    anyio.run(main)
