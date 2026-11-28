"""Shared helpers for the ops server tests: run a server on loopback and talk MCP to it."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

import anyio
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from rippleback.ops.server import OpsServer
from rippleback.ops.serving import serve_embedded

PUBLIC_HOST = "rippleback.duckdns.org"
JUDGE_ORIGIN = "https://claude.ai"
MODERN = "2026-07-28"
LEGACY = "2025-11-25"
JSON_HEADERS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}


@asynccontextmanager
async def serving(server: OpsServer) -> AsyncIterator[str]:
    """Run the server's app on a free loopback port and yield its /mcp URL."""
    async with serve_embedded(server.build_app()) as base:
        yield f"{base}/mcp"


@asynccontextmanager
async def mcp_client(
    url: str, mode: str = "legacy", headers: Mapping[str, str] | None = None
) -> AsyncIterator[Client]:
    """An SDK client in the given era, optionally sending extra headers such as Host and Origin."""
    async with create_mcp_http_client(headers=dict(headers or {})) as http:
        transport = streamable_http_client(url, http_client=http)
        async with Client(transport, mode=mode) as client:
            yield client


def structured(result: Any) -> dict[str, Any]:
    content = result.structured_content
    if isinstance(content, dict):
        return content
    return dict(json.loads(result.content[0].text))


def legacy_body(method: str, params: dict[str, Any] | None = None, request_id: int = 1) -> str:
    return json.dumps(
        {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}}
    )


def modern_body(method: str, params: dict[str, Any] | None = None, request_id: int = 1) -> str:
    meta = {
        "io.modelcontextprotocol/protocolVersion": MODERN,
        "io.modelcontextprotocol/clientCapabilities": {},
        "io.modelcontextprotocol/clientInfo": {"name": "raw-test", "version": "0"},
    }
    return json.dumps(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": {**(params or {}), "_meta": meta},
        }
    )


async def raw_post(
    url: str, body: str, *, modern: bool = False, headers: Mapping[str, str] | None = None
) -> httpx2.Response:
    sent = {**JSON_HEADERS, **(headers or {})}
    if modern:
        sent["MCP-Protocol-Version"] = MODERN
        sent["Mcp-Method"] = json.loads(body)["method"]
    async with httpx2.AsyncClient(timeout=10) as http:
        return await http.post(url, content=body, headers=sent)


async def wait_for_job(client: Client, job_id: str, deadline_s: float = 20.0) -> dict[str, Any]:
    started = time.monotonic()
    while True:
        job = structured(await client.call_tool("get_job", {"job_id": job_id}))
        if job["status"] in ("done", "error"):
            return job
        assert time.monotonic() - started < deadline_s, f"job {job_id} did not finish: {job}"
        await anyio.sleep(0.05)
