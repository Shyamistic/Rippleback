"""W03 acceptance: added gateway latency on loopback, p50 under 5 ms and p95 under 20 ms.

This starts the fake store and the gateway as separate processes on 127.0.0.1 and times 1,000
interleaved direct and gateway calls per tool (method in rippleback/gateway/bench.py). It measures
the machine as much as the code, so it runs only when asked (PowerShell):

    $env:RB_LATENCY_TEST = "1"
    .\\.venv\\Scripts\\python.exe -m pytest tests/gateway/test_gateway_latency.py -s
"""

from __future__ import annotations

import json
import os

import anyio
import pytest

from rippleback.gateway.bench import measure

P50_LIMIT_MS = 5.0
P95_LIMIT_MS = 20.0


@pytest.mark.skipif(
    os.environ.get("RB_LATENCY_TEST") != "1",
    reason="timing test on real loopback sockets; set RB_LATENCY_TEST=1 to run it",
)
def test_added_latency_on_loopback_is_within_the_plan_targets() -> None:
    calls, warmup = 1000, 100
    report = anyio.run(measure, calls, warmup)
    print(json.dumps(report, indent=2))
    for path in ("read_store_get", "write_store_write"):
        numbers = report[path]
        p50 = max(numbers["added_p50_ms"], numbers["paired_added_p50_ms"])
        p95 = max(numbers["added_p95_ms"], numbers["paired_added_p95_ms"])
        assert p50 < P50_LIMIT_MS, f"{path}: added p50 {p50} ms"
        assert p95 < P95_LIMIT_MS, f"{path}: added p95 {p95} ms"
    # Every gateway call was logged: task_start, 3 events per read, one read to fetch the base
    # version, and 4 events (tool_call, read, write, tool_result) per write.
    rounds = calls + warmup
    assert report["ledger_head_seq"] == 1 + 3 * rounds + 3 + 4 * rounds
