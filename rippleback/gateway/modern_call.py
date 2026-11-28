"""One `tools/call` to a tool server on the stateless revision 2026-07-28, as one HTTP POST.

At 2026-07-28 a call is a self-contained POST: no session, the protocol version and client
capabilities in `_meta`, the routing headers `MCP-Protocol-Version`, `Mcp-Method` and `Mcp-Name`,
plus `Mcp-Param-*` for arguments the tool's input schema annotates with `x-mcp-header` (spec
"Streamable HTTP", Request Metadata). The SDK client sends exactly this, but through a session,
a dispatcher and per-revision result validation that cost about 1.5 ms per call on the gateway's
hot path. Listing and connecting still go through the SDK client (upstream.py), which also drops
tools whose `x-mcp-header` annotations are invalid, as the spec requires of clients.

The reply may be a JSON body or an SSE stream ending with the response; both are handled.
"""

from __future__ import annotations

import itertools
import json
import re
from collections.abc import Iterator, Mapping
from typing import Any, Final

import httpx2
from mcp.shared.inbound import (
    MCP_METHOD_HEADER,
    MCP_NAME_HEADER,
    MCP_PROTOCOL_VERSION_HEADER,
    encode_header_value,
    mcp_param_headers,
)
from mcp_types import (
    CLIENT_CAPABILITIES_META_KEY,
    CLIENT_INFO_META_KEY,
    PROTOCOL_VERSION_META_KEY,
)

CLIENT_INFO: Final = {"name": "rippleback-gateway", "version": "0.1.0"}
_LINE_BREAK: Final = re.compile(r"\r\n|\r|\n")


class NoResponse(Exception):
    """The tool server's HTTP answer carried no JSON-RPC response for the request."""


def sse_messages(text: str) -> Iterator[dict[str, Any]]:
    """JSON objects carried in the `data` fields of an SSE body (WHATWG event-stream format)."""
    data: list[str] = []
    for line in [*_LINE_BREAK.split(text), ""]:
        if not line:
            if data:
                try:
                    value = json.loads("\n".join(data))
                except ValueError:
                    value = None
                if isinstance(value, dict):
                    yield value
                data = []
            continue
        if line.startswith(":"):
            continue
        field, _, value_text = line.partition(":")
        if field == "data":
            data.append(value_text.removeprefix(" "))


class ModernCaller:
    """Sends `tools/call` to one tool server over a shared HTTP client."""

    def __init__(self, http: httpx2.AsyncClient, url: str, protocol_version: str) -> None:
        self._http, self._url, self._version = http, url, protocol_version
        self._ids = itertools.count(1)

    async def call(
        self,
        name: str,
        arguments: Mapping[str, Any],
        caller: Mapping[str, Any] | None,
        header_map: Mapping[tuple[str, ...], str] | None,
    ) -> dict[str, Any]:
        """Return the JSON-RPC response object (it has `result` or `error`)."""
        request_id = next(self._ids)
        meta: dict[str, Any] = {
            PROTOCOL_VERSION_META_KEY: self._version,
            CLIENT_INFO_META_KEY: CLIENT_INFO,
            CLIENT_CAPABILITIES_META_KEY: {},
        }
        if caller:
            meta["rippleback"] = dict(caller)
        body = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": dict(arguments), "_meta": meta},
        }
        headers = {
            "accept": "application/json, text/event-stream",
            "content-type": "application/json",
            MCP_PROTOCOL_VERSION_HEADER: self._version,
            MCP_METHOD_HEADER: "tools/call",
            MCP_NAME_HEADER: encode_header_value(name),
        }
        if header_map:
            headers.update(mcp_param_headers(header_map, arguments))
        content = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        response = await self._http.post(self._url, content=content, headers=headers)
        return self._message(response, request_id)

    @staticmethod
    def _message(response: httpx2.Response, request_id: int) -> dict[str, Any]:
        kind = response.headers.get("content-type", "").lower()
        candidates: list[dict[str, Any]] = []
        if kind.startswith("text/event-stream"):
            candidates = list(sse_messages(response.text))
        elif kind.startswith("application/json"):
            try:
                value = response.json()
            except ValueError as exc:
                raise NoResponse(f"HTTP {response.status_code}: body is not JSON") from exc
            if isinstance(value, dict):
                candidates = [value]
        for message in candidates:
            # A server that could not parse the request answers with id null.
            if ("result" in message or "error" in message) and message.get("id") in (
                request_id,
                None,
            ):
                return message
        raise NoResponse(
            f"HTTP {response.status_code} without a JSON-RPC response ({kind or 'no type'})"
        )
