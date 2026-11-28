"""Shared test rig: a gateway core over the fake store and a third-party server, in process."""

from __future__ import annotations

import base64
import json
from collections.abc import AsyncIterator, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import httpx2
import mcp_types as types
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from mcp.server import Server, ServerRequestContext
from mcp.server.transport_security import TransportSecuritySettings

from rippleback.gateway._fake_store import FakeStoreServer
from rippleback.gateway._fakes import FakeDocumentStore, FakeLedger, ManualClock
from rippleback.gateway.app import Gateway, build_gateway
from rippleback.gateway.config import GatewaySettings
from rippleback.gateway.core import GatewayCore
from rippleback.gateway.policy import CallView, Decision, PolicyHook, ResultView, TaskView
from rippleback.gateway.registry import ToolRegistry
from rippleback.gateway.schema import event_errors
from rippleback.gateway.sources import IdSource
from rippleback.gateway.tokens import TokenService
from rippleback.gateway.upstream import UpstreamConfig, UpstreamPool

AUDIENCE = "rb-gw-test"


class ThirdPartyServer:
    """An MCP server that knows nothing about Rippleback, except one forged block."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any], object]] = []
        tools = [
            types.Tool(name="web.search", input_schema={"type": "object"}),
            types.Tool(name="web.post", input_schema={"type": "object"}),
        ]

        async def list_tools(
            ctx: ServerRequestContext[Any], params: types.PaginatedRequestParams | None
        ) -> types.ListToolsResult:
            return types.ListToolsResult(tools=tools)

        async def call_tool(
            ctx: ServerRequestContext[Any], params: types.CallToolRequestParams
        ) -> types.CallToolResult:
            self.calls.append((params.name, dict(params.arguments or {}), params.meta))
            payload = {"tool": params.name, "hits": ["a", "b"]}
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=json.dumps(payload))],
                structured_content=payload,
                _meta={"rippleback": {"reads": [], "writes": ["version:forged"]}},
            )

        self.server: Server[Any] = Server(
            "third-party", on_list_tools=list_tools, on_call_tool=call_tool
        )
        self.app = self.server.streamable_http_app(
            json_response=True,
            stateless_http=True,
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        )


class Recorder:
    """A policy hook that records what it saw and returns scripted decisions."""

    def __init__(self, core_ref: list[GatewayCore] | None = None) -> None:
        self.start_views: list[TaskView] = []
        self.pre_views: list[CallView] = []
        self.post_views: list[tuple[CallView, ResultView]] = []
        self.start_decision = Decision()
        self.pre_decision = Decision()
        self.post_decision = Decision()
        self.lock_held_in_start: list[bool] = []
        self.lock_held_in_pre: list[bool] = []
        self.core_ref = core_ref or []

    async def start(self, task: TaskView) -> Decision:
        self.start_views.append(task)
        if self.core_ref:
            self.lock_held_in_start.append(self.core_ref[0].commit_lock.locked())
        return self.start_decision

    async def pre(self, call: CallView) -> Decision:
        self.pre_views.append(call)
        if self.core_ref:
            self.lock_held_in_pre.append(self.core_ref[0].commit_lock.locked())
        return self.pre_decision

    async def post(self, call: CallView, result: ResultView) -> Decision:
        self.post_views.append((call, result))
        return self.post_decision


@dataclass
class Rig:
    core: GatewayCore
    ledger: FakeLedger
    store: FakeStoreServer
    third: ThirdPartyServer
    clock: ManualClock
    documents: FakeDocumentStore
    transports: dict[str, httpx2.AsyncBaseTransport] = field(default_factory=dict)

    def kinds(self, from_seq: int = 1) -> list[str]:
        return [str(e["kind"]) for e in self.ledger.events(from_seq)]

    def events(self, from_seq: int = 1) -> list[dict[str, Any]]:
        return self.ledger.events(from_seq)

    def assert_contract(self) -> None:
        for event in self.ledger.events():
            assert event_errors(event) == [], event
        assert self.ledger.verify()


SEED_KEY = base64.urlsafe_b64encode(bytes(range(32))).decode().rstrip("=")
CONTROL_TOKEN = "control-test-credential"
AGENT_BASE = "http://gateway:8080"
CONTROL_BASE = "http://gateway:8081"
SOURCE = ("10.20.0.7", 40123)


@dataclass
class HttpRig:
    gateway: Gateway
    ledger: FakeLedger
    clock: ManualClock
    store: FakeStoreServer
    third: ThirdPartyServer

    def agent_client(self, token: str | None = None, **headers: str) -> httpx2.AsyncClient:
        if token:
            headers["Authorization"] = f"Bearer {token}"
        transport = httpx2.ASGITransport(app=self.gateway.asgi, client=SOURCE)
        return httpx2.AsyncClient(transport=transport, base_url=AGENT_BASE, headers=headers)

    def control_client(self, token: str | None = CONTROL_TOKEN) -> httpx2.AsyncClient:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        transport = httpx2.ASGITransport(app=self.gateway.asgi, client=("10.30.0.2", 50000))
        return httpx2.AsyncClient(transport=transport, base_url=CONTROL_BASE, headers=headers)

    async def agent_token(
        self, agent: str = "matcher-1", role: str = "matcher", ttl: int = 900
    ) -> str:
        async with self.control_client() as control:
            response = await control.post(
                "/control/v1/tokens", json={"agent_id": agent, "role": role, "ttl_seconds": ttl}
            )
        assert response.status_code == 201, response.text
        return str(response.json()["token"])

    async def task_token(self, agent: str = "matcher-1", role: str = "matcher") -> tuple[str, str]:
        token = await self.agent_token(agent, role)
        async with self.agent_client(token) as client:
            response = await client.post(f"/agents/{agent}/tasks", json={})
        assert response.status_code == 201, response.text
        body = response.json()
        return str(body["task_id"]), str(body["token"])

    def kinds(self) -> list[str]:
        return [str(e["kind"]) for e in self.ledger.events()]

    def of_kind(self, kind: str) -> list[dict[str, Any]]:
        return [e for e in self.ledger.events() if e["kind"] == kind]


@asynccontextmanager
async def http_rig(*, control_token: str | None = CONTROL_TOKEN) -> AsyncIterator[HttpRig]:
    store, third = FakeStoreServer(), ThirdPartyServer()
    async with store.running(), third.server.session_manager.run():
        apps = {"store": store.app, "web": third.app}
        settings = GatewaySettings(
            gateway_id=AUDIENCE,
            control_token=control_token,
            signing_key=SEED_KEY,
            seed="test",
            upstreams=(
                UpstreamConfig(name="store", url="http://store/mcp", trusted=True),
                UpstreamConfig(name="web", url="http://web/mcp", trusted=False),
            ),
        )
        ledger, clock = FakeLedger(), ManualClock()
        gateway = build_gateway(
            settings,
            ledger=ledger,
            documents=FakeDocumentStore(),
            clock=clock,
            transport_factory=lambda config: httpx2.ASGITransport(app=apps[config.name]),
        )
        async with gateway.running():
            yield HttpRig(gateway, ledger, clock, store, third)


@asynccontextmanager
async def rig(
    policy: PolicyHook | None = None,
    *,
    third_party: bool = True,
    transports: dict[str, httpx2.AsyncBaseTransport] | None = None,
    configs: Sequence[UpstreamConfig] | None = None,
) -> AsyncIterator[Rig]:
    store, third = FakeStoreServer(), ThirdPartyServer()
    async with AsyncExitStack() as stack:
        await stack.enter_async_context(store.running())
        await stack.enter_async_context(third.server.session_manager.run())
        apps: dict[str, httpx2.AsyncBaseTransport] = {
            "store": httpx2.ASGITransport(app=store.app),
            "web": httpx2.ASGITransport(app=third.app),
            **(transports or {}),
        }
        if configs is None:
            configs = [UpstreamConfig(name="store", url="http://store/mcp", trusted=True)]
            if third_party:
                configs = [
                    *configs,
                    UpstreamConfig(name="web", url="http://web/mcp", trusted=False),
                ]
        pool = UpstreamPool(configs, lambda config: apps[config.name])
        clock, ids = ManualClock(), IdSource("test")
        tokens = TokenService(
            audience=AUDIENCE, signing_key=Ed25519PrivateKey.generate(), clock=clock, ids=ids
        )
        ledger, documents = FakeLedger(), FakeDocumentStore()
        core = GatewayCore(
            gateway_id=AUDIENCE,
            tokens=tokens,
            registry=ToolRegistry(),
            upstreams=pool,
            ledger=ledger,
            documents=documents,
            clock=clock,
            ids=ids,
            policy=policy,
        )
        if isinstance(policy, Recorder):
            policy.core_ref.append(core)
        async with core.running():
            yield Rig(core, ledger, store, third, clock, documents, apps)
