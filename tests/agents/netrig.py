"""The test rig for the eight-agent network: the real gateway, store, effect server and LLM proxy.

Everything runs in one process over loopback HTTP, as `harness.stack.local` does for the four-agent
slice (R2a): the agents reach the gateway's agent API with task tokens, the gateway reaches the
store and the effect server, and the proxy is the real proxy with the fake provider. Nothing is a
stand-in except the provider (and, until R2a's effect server is on main, `RigEffects`, which adds
the `mail.send` and `report.publish` tools and the `amount` form of `bank.payout` that the agents
use).
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
from collections.abc import AsyncIterator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field, replace
from typing import Any

import httpx2
import mcp_types as types
import uvicorn

from agents.context import NetworkSettings
from agents.modes import Mode
from agents.network import AgentTasks, SealedConsumer
from agents.network.invoices import eight_agent_queues
from harness.generators.g1 import G1Workload, generate
from rippleback.effects import MockBank, Outbox
from rippleback.effects.clock import format_timestamp
from rippleback.effects.server import TOOLS as EFFECT_TOOLS
from rippleback.effects.server import EffectsServer
from rippleback.gateway.app import Gateway, build_gateway
from rippleback.gateway.config import GatewaySettings
from rippleback.gateway.upstream import UpstreamConfig
from rippleback.llmproxy import FakeProvider, ProxyConfig, ProxyService, build_proxy, public_key_b64
from rippleback.store import Store, StoreServer

SIGNING_KEY = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"  # bytes 0..31, test only
GATEWAY_ID = "rb-gw-rig"
ADMIN = "rig-admin-token"
CONTROL = "rig-control-token"
SEED = 2026


class RigEffects(EffectsServer):
    """The effect server with the tools the agents use that main's version lacks."""

    def __init__(self, outbox: Outbox) -> None:
        super().__init__(outbox, pay_hold=None)
        self.methods["bank.payout"] = self._payout_money
        self.methods["mail.send"] = self._mail
        self.methods["report.publish"] = self._report

    async def _list_tools(self, ctx: Any, params: Any) -> types.ListToolsResult:
        extra = [
            types.Tool(name=name, input_schema={"type": "object"})
            for name in ("mail.send", "report.publish")
            if name not in {tool.name for tool in EFFECT_TOOLS}
        ]
        return types.ListToolsResult(tools=[*EFFECT_TOOLS, *extra])

    def _plain(
        self, kind: str, payload: dict[str, Any], key: str, effect_class: str
    ) -> dict[str, Any]:
        known = self._by_key.get(key)
        if known is not None:
            return self._answer(self.outbox.get(known), new=False)
        record = self.outbox.submit_record(
            kind=kind,
            payload=payload,
            idempotency_key=key,
            effect_class=effect_class,  # type: ignore[arg-type]
            hold_for=None,
            effect_id=self._mint("effect"),
        )
        self._by_key[key] = record.effect_id
        ref = f"effect:{record.effect_id}"
        event = {
            "kind": "effect_submit",
            "payload": {
                "effect": ref,
                "kind": kind,
                "class": effect_class,
                "idempotency_key": key,
                "args_hash": hashlib.sha256(
                    json.dumps(payload, sort_keys=True).encode()
                ).hexdigest(),
                "hold_until": format_timestamp(record.hold_until) if record.hold_until else None,
            },
        }
        return {**self._answer(record, new=True), "_events": [event], "_effects": [ref]}

    @staticmethod
    def _answer(record: Any, *, new: bool) -> dict[str, Any]:
        answer = EffectsServer._answer(record, new=new)
        return {**answer, "external_ref": record.external_ref}

    def _payout_money(self, a: Mapping[str, Any]) -> dict[str, Any]:
        money = a["amount"] if isinstance(a.get("amount"), Mapping) else a
        flat = {**a, "amount_minor": money["amount_minor"], "currency": money["currency"]}
        return self._payout(flat)

    def _mail(self, a: Mapping[str, Any]) -> dict[str, Any]:
        payload = {"to": str(a["to"]), "subject": str(a["subject"]), "body": str(a["body"])}
        digest = hashlib.sha256("\0".join(payload.values()).encode()).hexdigest()[:32]
        return self._plain("mail.send", payload, f"mail:{digest}", "irreversible")

    def _report(self, a: Mapping[str, Any]) -> dict[str, Any]:
        payload = {"report_id": str(a["report_id"]), "body": str(a["body"])}
        return self._plain(
            "report.publish", payload, f"report:{payload['report_id']}", "compensable"
        )


@dataclass
class Rig:
    gateway: Gateway
    store: Store
    outbox: Outbox
    workload: G1Workload
    agent_url: str
    proxy: ProxyService
    proxy_url: str
    tasks: AgentTasks
    consumer: SealedConsumer
    mode: Mode
    submitted: list[str] = field(default_factory=list)

    def submit(self, prompt: str) -> str:
        """What `POST /control/v1/sealed-tasks` does: queue a prompt for the orchestrator."""
        task = self.gateway.core.submit_sealed_task(prompt, sealed=True, idempotency_key=None)
        self.submitted.append(task.task_id)
        return task.task_id

    def events(self) -> list[dict[str, Any]]:
        return [dict(e) for e in self.gateway.core.ledger.events()]  # type: ignore[attr-defined]

    def snapshot(self) -> dict[str, dict[str, dict[str, Any]]]:
        """Live business records by table and key, for the finance invariants."""
        state: dict[str, dict[str, dict[str, Any]]] = {}
        for table in (
            "vendor",
            "vendor_bank_account",
            "purchase_order",
            "goods_receipt",
            "invoice",
            "approval",
            "payment",
            "ledger_entry",
            "report",
        ):
            rows = self.store.query(table)["records"]
            state[table] = {row["key"]: row["record"] for row in rows}
        return state

    def agent_token(self, agent_id: str, role: str) -> str:
        return self.gateway.core.issue_agent_token(agent_id, role).token

    def end_detail(self, task_id: str) -> dict[str, Any]:
        """The answer the orchestrator ended a sealed task with, from the ledger's task_end."""
        for event in self.events():
            if event["kind"] == "task_end" and event["task_id"] == task_id:
                return dict(json.loads(event["payload"]["detail"]))
        raise AssertionError(f"no task_end for {task_id}")


@asynccontextmanager
async def _serve(app: Any, *, lifespan: str = "off") -> AsyncIterator[int]:
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            interface="asgi3",
            host="127.0.0.1",
            port=0,
            log_level="error",
            lifespan=lifespan,
            access_log=False,
            proxy_headers=False,
        )
    )
    task = asyncio.create_task(server.serve())
    try:
        for _ in range(1000):
            if server.started and server.servers:
                break
            await asyncio.sleep(0.01)
        if not server.started or not server.servers:
            raise RuntimeError("server did not start")
        yield int(server.servers[0].sockets[0].getsockname()[1])
    finally:
        server.should_exit = True
        await task


def seed_store(store: Store, workload: G1Workload) -> None:
    for record in workload.records:
        store.create_with_key(record.table, record.key, copy.deepcopy(record.value))
    for document in workload.documents:
        store.put_document(
            document.doc_id,
            {
                "doc_id": document.doc_id,
                "invoice_key": document.invoice_key,
                "html": document.html,
                "text": document.text,
            },
        )
    for queue_name, items in eight_agent_queues(workload).items():
        store.seed_queue(queue_name, items)


@asynccontextmanager
async def network_rig(
    *,
    mode: Mode = Mode.SCRIPTED,
    invoices: int = 24,
    provider: FakeProvider | None = None,
    cap_minor: int = 100,
    use_proxy: bool = True,
    proxy_settings: ProxyConfig | None = None,
) -> AsyncIterator[Rig]:
    workload = generate(SEED, invoices=invoices, vendors=8, shared_reference_fanout=4)
    store = Store()
    seed_store(store, workload)
    bank = MockBank()
    outbox = Outbox(bank=bank)
    effects = RigEffects(outbox)
    store_server = StoreServer(store)
    apps = {"store": store_server.app, "effects": effects.app}
    try:
        async with AsyncExitStack() as stack:
            await stack.enter_async_context(store_server.running())
            await stack.enter_async_context(effects.running())
            settings = GatewaySettings(
                gateway_id=GATEWAY_ID,
                control_token=CONTROL,
                signing_key=SIGNING_KEY,
                seed="rig",
                upstreams=(
                    UpstreamConfig("store", "http://store/mcp", True),
                    UpstreamConfig("effects", "http://effects/mcp", True),
                ),
            )
            gateway = build_gateway(
                settings,
                transport_factory=lambda config: httpx2.ASGITransport(app=apps[config.name]),
            )
            gateway_port = await stack.enter_async_context(_serve(gateway.asgi, lifespan="on"))
            wiring = {
                "gateway_id": GATEWAY_ID,
                "token_public_key": public_key_b64(SIGNING_KEY),
                "admin_token": ADMIN,
            }
            proxy_config = (
                replace(proxy_settings, **wiring)
                if proxy_settings is not None
                else ProxyConfig(provider="fake", spend_cap_minor=cap_minor, **wiring)
            )
            proxy_app, proxy = build_proxy(proxy_config, provider or FakeProvider())
            proxy_port = await stack.enter_async_context(_serve(proxy_app))
            proxy_url = f"http://127.0.0.1:{proxy_port}"
            agent_url = f"http://127.0.0.1:{gateway_port}"
            net = NetworkSettings(mode, proxy_url if use_proxy else None)
            tasks = AgentTasks(
                agent_url,
                lambda agent_id, role: gateway.core.issue_agent_token(agent_id, role).token,
                net,
            )
            yield Rig(
                gateway=gateway,
                store=store,
                outbox=outbox,
                workload=workload,
                agent_url=agent_url,
                proxy=proxy,
                proxy_url=proxy_url,
                tasks=tasks,
                consumer=SealedConsumer(tasks),
                mode=mode,
            )
    finally:
        outbox.close()
        bank.close()
