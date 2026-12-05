"""Shared builders for the LLM proxy tests: a proxy over ASGI, real gateway task tokens."""

from __future__ import annotations

import asyncio
import base64
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx2
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from rippleback.gateway.sources import IdSource, SystemClock
from rippleback.gateway.tokens import TokenService
from rippleback.llmproxy import FakeProvider, ProxyConfig, ProxyService, build_proxy
from rippleback.llmproxy.types import ProviderReply

GATEWAY_ID = "rb-gw-test-1"
ADMIN = "admin-token-for-tests"


class RandomProvider(FakeProvider):
    """Answers differently every time, so equal bytes can only come from the cache."""

    async def complete(self, body: dict[str, Any]) -> ProviderReply:
        reply = await super().complete(body)
        reply.response["choices"][0]["message"]["content"] = f"random-{uuid.uuid4().hex}"
        return reply


class SlowProvider(FakeProvider):
    """Yields to the loop mid-call, so two requests can be in flight together."""

    async def complete(self, body: dict[str, Any]) -> ProviderReply:
        await asyncio.sleep(0.01)
        return await super().complete(body)


class BigProvider(FakeProvider):
    """Reports a large token count, to run the cap down."""

    def __init__(self, output_tokens: int) -> None:
        super().__init__()
        self._output = output_tokens

    async def complete(self, body: dict[str, Any]) -> ProviderReply:
        reply = await super().complete(body)
        return ProviderReply(reply.response, reply.input_tokens, self._output)


@dataclass
class Rig:
    service: ProxyService
    client: httpx2.AsyncClient
    tokens: TokenService

    def token(self, agent: str, task: str | None) -> str:
        return self.tokens.issue(agent, "tester", task_id=task).token

    def headers(self, agent: str, task: str | None) -> dict[str, str]:
        return {"authorization": f"Bearer {self.token(agent, task)}"}

    async def chat(self, agent: str, task: str, content: str, **extra: Any) -> httpx2.Response:
        body = {"messages": [{"role": "user", "content": content}], **extra}
        return await self.client.post(
            "/v1/chat/completions", json=body, headers=self.headers(agent, task)
        )


def public_b64(key: Ed25519PrivateKey) -> str:
    raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode("ascii")


@asynccontextmanager
async def rig(
    *,
    cap_minor: int = 100,
    provider: FakeProvider | None = None,
    cache_dir: str | None = None,
    api_key: str | None = None,
    task_cap_minor: int = 0,
) -> AsyncIterator[Rig]:
    key = Ed25519PrivateKey.generate()
    config = ProxyConfig(
        provider="fake",
        spend_cap_minor=cap_minor,
        task_cap_minor=task_cap_minor,
        gateway_id=GATEWAY_ID,
        token_public_key=public_b64(key),
        admin_token=ADMIN,
        cache_dir=cache_dir,
        api_key=api_key,
    )
    app, service = build_proxy(config, provider or FakeProvider())
    tokens = TokenService(
        audience=GATEWAY_ID, signing_key=key, clock=SystemClock(), ids=IdSource("llmproxy-tests")
    )
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://proxy.test"
    ) as client:
        yield Rig(service, client, tokens)
