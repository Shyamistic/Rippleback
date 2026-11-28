"""Added latency of the gateway on loopback (W03 acceptance: p50 under 5 ms, p95 under 20 ms).

Method. The fake store and the gateway run as two separate processes on 127.0.0.1, as they would
in production. One client process holds two MCP SDK clients on revision 2026-07-28 with identical
settings: one talks to the store directly, the other to the same store through the gateway. Each
round makes one direct call and one gateway call, alternating which goes first, for `store.get`
(a read) and `store.write` (a write on its own record, so both paths see the same store work).
Warm-up rounds are discarded. Added latency is reported two ways: the difference of the two
paths' percentiles, and the percentiles of the per-round differences. The gateway's own handler
time without the upstream wait comes from its control API health report.

    python -m rippleback.gateway.bench --calls 2000 [--json out/latency.json]
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import AsyncExitStack, contextmanager
from typing import IO, Any

import anyio
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

Call = Callable[[], Awaitable[Any]]


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))], 3)


@contextmanager
def spawn(args: list[str], env: dict[str, str]) -> Iterator[IO[bytes]]:
    """Run `python <args>` until the block ends; yield its combined output log."""
    with tempfile.TemporaryFile() as log:
        child = subprocess.Popen(
            [sys.executable, *args], env=env, stdout=log, stderr=subprocess.STDOUT
        )
        try:
            yield log
        finally:
            child.terminate()
            child.wait(timeout=10)


async def wait_for_port(port: int, deadline: float, logs: list[IO[bytes]]) -> None:
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            await anyio.sleep(0.05)
    output = b""
    for log in logs:
        log.seek(0)
        output += log.read()
    text = output.decode("utf-8", "replace")[-4000:]
    raise TimeoutError(f"nothing listens on port {port}; process output:\n{text}")


async def _timed(call: Call) -> float:
    start = time.perf_counter()
    result = await call()
    elapsed = (time.perf_counter() - start) * 1000
    if getattr(result, "is_error", False):
        raise RuntimeError(f"call failed: {result.structured_content}")
    return elapsed


def summary(direct: list[float], gateway: list[float]) -> dict[str, float]:
    paired = [g - d for d, g in zip(direct, gateway, strict=True)]
    return {
        "direct_p50_ms": pct(direct, 0.50),
        "direct_p95_ms": pct(direct, 0.95),
        "gateway_p50_ms": pct(gateway, 0.50),
        "gateway_p95_ms": pct(gateway, 0.95),
        "added_p50_ms": round(pct(gateway, 0.50) - pct(direct, 0.50), 3),
        "added_p95_ms": round(pct(gateway, 0.95) - pct(direct, 0.95), 3),
        "paired_added_p50_ms": pct(paired, 0.50),
        "paired_added_p95_ms": pct(paired, 0.95),
    }


async def _rounds(direct: Call, gateway: Call, calls: int, warmup: int) -> dict[str, float]:
    d_times: list[float] = []
    g_times: list[float] = []
    for i in range(warmup + calls):
        if i % 2:
            g, d = await _timed(gateway), await _timed(direct)
        else:
            d, g = await _timed(direct), await _timed(gateway)
        if i >= warmup:
            d_times.append(d)
            g_times.append(g)
    return summary(d_times, g_times)


async def measure(
    calls: int = 1000, warmup: int = 100, startup_seconds: float = 30.0
) -> dict[str, Any]:
    store_port, agent_port, control_port = free_port(), free_port(), free_port()
    token = secrets.token_hex(16)
    env = {
        **os.environ,
        "PYTHONUNBUFFERED": "1",
        "RB_GATEWAY_ID": "rb-gw-bench",
        "RB_AGENT_PORT": str(agent_port),
        "RB_CONTROL_PORT": str(control_port),
        "RB_CONTROL_TOKEN": token,
        "RB_UPSTREAMS": f"store=http://127.0.0.1:{store_port}/mcp",
        "RB_LOG_LEVEL": "WARNING",
        "RB_SEED": "bench",
    }
    deadline = time.monotonic() + startup_seconds
    store_args = ["-m", "rippleback.gateway._fake_store", "--port", str(store_port)]
    with spawn(store_args, env) as store_log:
        await wait_for_port(store_port, deadline, [store_log])
        with spawn(["-m", "rippleback.gateway"], env) as gateway_log:
            await wait_for_port(control_port, deadline, [store_log, gateway_log])
            return await _measure(store_port, agent_port, control_port, token, calls, warmup)


async def _measure(
    store_port: int, agent_port: int, control_port: int, token: str, calls: int, warmup: int
) -> dict[str, Any]:
    control = httpx2.AsyncClient(
        base_url=f"http://127.0.0.1:{control_port}", headers={"Authorization": f"Bearer {token}"}
    )
    async with control, AsyncExitStack() as stack:
        issued = await control.post("/control/v1/agents/bench-1/tasks", json={"role": "bench"})
        issued.raise_for_status()
        gw_http = httpx2.AsyncClient(headers={"Authorization": f"Bearer {issued.json()['token']}"})
        await stack.enter_async_context(gw_http)
        gw_url = f"http://127.0.0.1:{agent_port}/agents/bench-1/mcp"
        gw = await stack.enter_async_context(
            Client(
                streamable_http_client(gw_url, http_client=gw_http), mode="2026-07-28", cache=None
            )
        )
        direct = await stack.enter_async_context(
            Client(f"http://127.0.0.1:{store_port}/mcp", mode="2026-07-28", cache=None)
        )
        reads = await _rounds(
            lambda: direct.call_tool("store.get", {"key": "invoice:INV-2"}),
            lambda: gw.call_tool("store.get", {"key": "invoice:INV-1"}),
            calls,
            warmup,
        )
        bases: dict[str, str] = {}
        for client, key in ((direct, "invoice:INV-2"), (gw, "invoice:INV-1")):
            got = await client.call_tool("store.get", {"key": key})
            bases[key] = got.structured_content["record"]["version"]

        def writer(client: Client, key: str) -> Call:
            async def write() -> object:
                value = {"invoice_number": key[8:], "vendor_id": "V1", "status": "seen"}
                result = await client.call_tool(
                    "store.write", {"key": key, "base_version": bases[key], "value": value}
                )
                bases[key] = result.structured_content["version"]
                return result

            return write

        writes = await _rounds(
            writer(direct, "invoice:INV-2"), writer(gw, "invoice:INV-1"), calls, warmup
        )
        health = (await control.get("/control/v1/health")).json()
    return {
        "method": "loopback; store and gateway in separate processes; MCP SDK 2.3.0 clients on "
        "2026-07-28; direct and gateway calls interleaved, order alternating; warm-up discarded",
        "calls_per_path": calls,
        "warmup_rounds": warmup,
        "read_store_get": reads,
        "write_store_write": writes,
        "gateway_internal_ms": health["gateway"],
        "ledger_head_seq": health["ledger"]["head_seq"],
        "python": sys.version.split()[0],
        "platform": sys.platform,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--calls", type=int, default=1000)
    parser.add_argument("--warmup", type=int, default=100)
    parser.add_argument("--json", help="also write the report to this file")
    args = parser.parse_args()
    report = anyio.run(measure, args.calls, args.warmup)
    text = json.dumps(report, indent=2)
    print(text)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")


if __name__ == "__main__":
    main()
