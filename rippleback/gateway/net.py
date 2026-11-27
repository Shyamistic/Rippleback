"""HTTP helpers shared by the agent API and the control API.

Raw ASGI, so the agent path adds as little latency as possible. Source attribution trusts
`X-Forwarded-For` only from configured proxy addresses; everything else uses the socket peer.
"""

from __future__ import annotations

import json
import socket
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

import anyio.to_thread
from starlette.types import Receive, Scope, Send

MAX_BODY = 1024 * 1024


class BadRequest(Exception):
    """The request body or parameters are not acceptable."""


@dataclass(frozen=True, slots=True)
class NetPolicy:
    trusted_proxies: frozenset[str] = frozenset()
    allowed_origins: frozenset[str] = frozenset()
    resolve_names: bool = False


def header(scope: Scope, name: str) -> str | None:
    wanted = name.lower().encode("latin-1")
    for key, value in scope.get("headers", []):
        if key == wanted:
            return str(value.decode("latin-1"))
    return None


def bearer(scope: Scope) -> str | None:
    value = header(scope, "authorization")
    if value is None or value[:7].lower() != "bearer ":
        return None
    return value[7:].strip() or None


async def send_json(
    send: Send, status: int, body: Mapping[str, Any], headers: Iterable[tuple[str, str]] = ()
) -> None:
    data = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    raw = [(b"content-type", b"application/json"), (b"content-length", str(len(data)).encode())]
    raw += [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in headers]
    await send({"type": "http.response.start", "status": status, "headers": raw})
    await send({"type": "http.response.body", "body": data})


async def read_json(receive: Receive) -> dict[str, Any]:
    """The request body as a JSON object; an empty body is `{}`."""
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message["type"] != "http.request":
            break
        chunk = message.get("body", b"")
        size += len(chunk)
        if size > MAX_BODY:
            raise BadRequest("the request body is larger than 1 MiB")
        chunks.append(chunk)
        if not message.get("more_body", False):
            break
    raw = b"".join(chunks).strip()
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise BadRequest("the request body is not JSON") from exc
    if not isinstance(value, dict):
        raise BadRequest("the request body must be a JSON object")
    return value


def origin_allowed(scope: Scope, policy: NetPolicy) -> bool:
    """MCP Streamable HTTP: a present Origin that is not allowed gets 403 (DNS rebinding)."""
    origin = header(scope, "origin")
    return origin is None or origin in policy.allowed_origins


@dataclass
class SourceResolver:
    """Names the source of a request for `bypass_attempt.source`: container name and address."""

    policy: NetPolicy
    _names: dict[str, str] = field(default_factory=dict)

    def address(self, scope: Scope) -> str:
        client = scope.get("client")
        peer = str(client[0]) if client else "unknown"
        forwarded = header(scope, "x-forwarded-for")
        if peer in self.policy.trusted_proxies and forwarded:
            hops = [hop.strip() for hop in forwarded.split(",") if hop.strip()]
            for hop in reversed(hops):
                if hop not in self.policy.trusted_proxies:
                    return hop
        return peer

    async def source(self, scope: Scope) -> str:
        address = self.address(scope)
        if not self.policy.resolve_names or address == "unknown":
            return address
        if address not in self._names:
            self._names[address] = await anyio.to_thread.run_sync(_reverse, address)
        name = self._names[address]
        return f"{name} ({address})" if name and name != address else address


def _reverse(address: str) -> str:
    try:
        return socket.gethostbyaddr(address)[0]
    except OSError:
        return ""
