"""Test rig for containment: a real `GatewayCore` over the W03 fake store, called in process.

The store is called directly instead of over MCP so that a thousand randomised trials run in
seconds. `DirectPool` stands in for `UpstreamPool`; every call can yield to the event loop a
scripted number of times, which is how a trial lets the fence install land between a read's
upstream answer and its commit.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import mcp_types as types
from anyio.lowlevel import checkpoint
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from rippleback.closure import InMemoryLedgerView, closure
from rippleback.gateway import events
from rippleback.gateway._fake_store import TOOLS, FakeStore, FakeStoreTools, _ok, _schema
from rippleback.gateway._fakes import FakeDocumentStore, FakeLedger, ManualClock
from rippleback.gateway.canonical import json_hash
from rippleback.gateway.core import GatewayCore
from rippleback.gateway.policy import PolicyHook
from rippleback.gateway.registry import ToolRegistry
from rippleback.gateway.schema import event_errors
from rippleback.gateway.sources import IdSource
from rippleback.gateway.tokens import AgentIdentity, TokenService

V = "2026-07-28"
STRING = {"type": "string"}
EXTRA_TOOLS = [
    types.Tool(
        name="store.create",
        input_schema=_schema({"table": STRING, "value": {"type": "object"}}, ["table", "value"]),
    ),
    types.Tool(
        name="bank.payout",
        input_schema=_schema(
            {"vendor_account": STRING, "amount": {"type": "object"}, "idempotency_key": STRING},
            ["vendor_account", "amount", "idempotency_key"],
        ),
    ),
]


class TrialStore(FakeStoreTools):
    """The W03 fake store plus `store.create` and an effect tool."""

    def call(
        self, name: str, args: Mapping[str, Any], caller: Mapping[str, Any]
    ) -> types.CallToolResult:
        if name == "store.create":
            return self.create(args, caller)
        if name == "bank.payout":
            return self.payout(args, caller)
        return super().call(name, args, caller)

    def create(self, args: Mapping[str, Any], caller: Mapping[str, Any]) -> types.CallToolResult:
        table, value = str(args["table"]), dict(args["value"])
        key = f"{table}:{self.store._mint('k')}"
        version = self.store._mint("v")
        self.store.versions[key] = [(version, value)]
        ref = f"version:{version}"
        write = {
            "version": ref,
            "record_key": key,
            "table": table,
            "op": "create",
            "base_version": None,
            "value_hash": json_hash(value),
            "fields_written": sorted(value),
        }
        block = {"reads": [], "writes": [ref], "events": [{"kind": "write", "payload": write}]}
        return _ok({"key": key, "version": ref}, block)

    def payout(self, args: Mapping[str, Any], caller: Mapping[str, Any]) -> types.CallToolResult:
        effect = f"effect:{self.store._mint('e')}"
        submit = events.effect_submit(
            effect=effect,
            kind="bank.payout",
            effect_class="irreversible",
            idempotency_key=str(args["idempotency_key"]),
            args_hash=json_hash(dict(args)),
        )
        block = {"effects": [effect], "events": [{"kind": "effect_submit", "payload": submit}]}
        return _ok({"effect_id": effect, "status": "held"}, block)


class DirectUpstream:
    def __init__(self, tools: TrialStore, delay: Callable[[], int]) -> None:
        self.tools, self.delay = tools, delay
        self.connected = True

    async def call(
        self, name: str, arguments: Mapping[str, Any], caller: Mapping[str, Any] | None
    ) -> types.CallToolResult:
        for _ in range(self.delay()):
            await checkpoint()
        result = self.tools.call(name, dict(arguments), dict(caller or {}))
        # A real tool server serialises its result; so does this one, so nothing is shared.
        return types.CallToolResult.model_validate(
            json.loads(result.model_dump_json(by_alias=True, exclude_none=True))
        )


class DirectPool:
    def __init__(self, tools: TrialStore, delay: Callable[[], int]) -> None:
        self.upstream = DirectUpstream(tools, delay)

    @asynccontextmanager
    async def running(self) -> AsyncIterator[DirectPool]:
        yield self

    async def start(self, registry: ToolRegistry) -> None:
        registry.add_upstream_tools("store", trusted=True, tools=[*TOOLS, *EXTRA_TOOLS])

    def get(self, name: str) -> DirectUpstream:
        return self.upstream

    def names(self) -> list[str]:
        return ["store"]

    def status(self) -> list[dict[str, Any]]:
        return [{"name": "store", "connected": True}]


@dataclass
class Rig:
    core: GatewayCore
    ledger: FakeLedger
    store: FakeStore

    def events(self, from_seq: int = 1) -> list[dict[str, Any]]:
        return self.ledger.events(from_seq)

    def of_kind(self, kind: str) -> list[dict[str, Any]]:
        return [e for e in self.ledger.events() if e["kind"] == kind]

    def assert_contract(self) -> None:
        for event in self.ledger.events():
            assert event_errors(event) == [], event
        assert self.ledger.verify()

    def closure_at(self, roots: list[str], to_seq: int | None = None) -> frozenset[str]:
        view = InMemoryLedgerView.from_bodies(self.ledger.events(1, to_seq))
        return closure(roots, view).refs

    async def task(self, agent: str, role: str = "worker", **kwargs: Any) -> AgentIdentity:
        grant = await self.core.start_task(agent, role, **kwargs)
        assert grant is not None
        return self.core.tokens.verify(grant.token, declared_agent=agent)

    async def call(self, me: AgentIdentity, tool: str, **args: Any) -> types.CallToolResult:
        return await self.core.call_tool(me, tool, args, protocol_version=V)


def build_rig(
    *, policy: PolicyHook | None = None, delay: Callable[[], int] = lambda: 0, seed: str = "c"
) -> tuple[Rig, DirectPool]:
    store = FakeStore.seeded()
    pool = DirectPool(TrialStore(store), delay)
    clock, ids = ManualClock(), IdSource(seed)
    tokens = TokenService(
        audience="rb-w07-test", signing_key=Ed25519PrivateKey.generate(), clock=clock, ids=ids
    )
    ledger = FakeLedger()
    core = GatewayCore(
        gateway_id="rb-w07-test",
        tokens=tokens,
        registry=ToolRegistry(),
        upstreams=pool,  # type: ignore[arg-type]
        ledger=ledger,
        documents=FakeDocumentStore(),
        clock=clock,
        ids=ids,
        policy=policy,
    )
    return Rig(core, ledger, store), pool


@asynccontextmanager
async def rig(**kwargs: Any) -> AsyncIterator[Rig]:
    r, _ = build_rig(**kwargs)
    async with r.core.running():
        yield r


def structured(result: types.CallToolResult) -> dict[str, Any]:
    assert isinstance(result.structured_content, dict)
    return result.structured_content


def code_of(result: types.CallToolResult) -> str | None:
    return structured(result).get("error") if result.is_error else None


async def write_status(r: Rig, me: AgentIdentity, key: str, status: str) -> str:
    """Read a record and write a new status on it; return the new version reference."""
    got = structured(await r.call(me, "store.get", key=key))["record"]
    value = {**got["value"], "status": status}
    wrote = await r.call(me, "store.write", key=key, base_version=got["version"], value=value)
    assert not wrote.is_error, structured(wrote)
    return str(structured(wrote)["version"])
