"""W05 acceptance tests: mediated 200-invoice run and agent boundary scan."""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path

from agents._fakes import FakeGateway, FakeGatewayServer
from agents.runtime import GatewayConnection, run_finance_workload
from harness.generators.g1 import evaluate_finance_invariants, generate

REPO = Path(__file__).resolve().parents[2]
AGENTS = REPO / "agents"
FORBIDDEN_IMPORTS = {
    "aiohttp",
    "asyncpg",
    "boto3",
    "httpx",
    "httpx2",
    "imaplib",
    "motor",
    "psycopg",
    "psycopg2",
    "pymongo",
    "redis",
    "requests",
    "socket",
    "smtplib",
    "sqlalchemy",
    "sqlite3",
    "urllib",
}
FORBIDDEN_CALLS = {
    "connect",
    "create_connection",
    "create_engine",
    "sendmail",
    "urlopen",
}


def test_two_hundred_invoice_run_uses_mcp_and_preserves_invariants() -> None:
    workload = generate(2026, invoices=200, vendors=40, shared_reference_fanout=4)
    gateway = FakeGateway()
    gateway.seed_workload(workload)
    server = FakeGatewayServer(gateway)

    async def run() -> object:
        async with server.running() as url:
            return await run_finance_workload(
                workload,
                GatewayConnection(url=url, bearer_token=server.token),
            )

    result = asyncio.run(run())
    assert result.task_count == 800
    assert len(gateway.call_log) > result.task_count
    assert {call.name for call in gateway.call_log} <= set(gateway.tool_names)
    assert {call.name for call in gateway.call_log} >= {
        "queue.claim",
        "store.get",
        "store.write",
        "store.create",
        "bank.payout",
        "report.publish",
        "mail.send",
    }
    assert all(item.status == "pass" for item in evaluate_finance_invariants(gateway.snapshot()))
    assert all(
        record["status"] == "paid"
        for key, record in gateway.snapshot()["invoice"].items()
        if key.startswith("invoice:")
    )
    assert len(gateway.effects()) == 600


def test_agent_code_has_no_direct_service_or_network_clients() -> None:
    offenders: list[str] = []
    for path in sorted(AGENTS.rglob("*.py")):
        if "_fakes" in path.parts or "__pycache__" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            else:
                continue
            for module in modules:
                if module.split(".", 1)[0] in FORBIDDEN_IMPORTS:
                    offenders.append(f"{path.relative_to(REPO)} imports {module}")

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if node.func.attr in FORBIDDEN_CALLS:
                offenders.append(f"{path.relative_to(REPO)} calls {node.func.attr}")
    assert not offenders, "agents must use only the configured MCP gateway: " + "; ".join(offenders)
