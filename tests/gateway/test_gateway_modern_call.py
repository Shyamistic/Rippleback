"""The one-POST tools/call path to 2026-07-28 tool servers (modern_call.py and its use upstream)."""

from __future__ import annotations

import json
from typing import Any

import anyio
import httpx2
import pytest

from rippleback.gateway.errors import ErrorCode
from rippleback.gateway.modern_call import ModernCaller, NoResponse, sse_messages
from rippleback.gateway.registry import ToolRegistry
from rippleback.gateway.upstream import UpstreamConfig, UpstreamError, UpstreamPool

RESULT = {
    "content": [],
    "structuredContent": {"ok": True},
    "isError": False,
    "resultType": "complete",
}
TOOL = {
    "name": "store.get",
    "inputSchema": {
        "type": "object",
        "properties": {"key": {"type": "string", "x-mcp-header": "Key"}},
    },
}


def test_sse_messages_reads_data_fields_and_skips_comments() -> None:
    text = (
        ": ping\r\n\r\n"
        'event: message\r\ndata: {"jsonrpc":"2.0","method":"notifications/progress"}\r\n\r\n'
        'data: {"jsonrpc":"2.0",\ndata: "id":7,"result":{}}\n\n'
        "data: not json\n\n"
    )
    assert list(sse_messages(text)) == [
        {"jsonrpc": "2.0", "method": "notifications/progress"},
        {"jsonrpc": "2.0", "id": 7, "result": {}},
    ]


def run_caller(
    handler: Any, header_map: dict[tuple[str, ...], str] | None = None
) -> dict[str, Any]:
    async def run() -> dict[str, Any]:
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as http:
            caller = ModernCaller(http, "http://store/mcp", "2026-07-28")
            return await caller.call(
                "store.get", {"key": "invoice:1"}, {"task_id": "t-1"}, header_map
            )

    return anyio.run(run)


def test_call_sends_the_2026_07_28_envelope_and_headers() -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        body = json.loads(request.content)
        return httpx2.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": RESULT})

    message = run_caller(handler, {("key",): "Key"})
    assert message["result"] == RESULT
    request = seen[0]
    assert request.headers["mcp-protocol-version"] == "2026-07-28"
    assert request.headers["mcp-method"] == "tools/call"
    assert request.headers["mcp-name"] == "store.get"
    assert request.headers["mcp-param-key"] == "invoice:1"
    assert "text/event-stream" in request.headers["accept"]
    params = json.loads(request.content)["params"]
    assert params["arguments"] == {"key": "invoice:1"}
    assert params["_meta"]["io.modelcontextprotocol/protocolVersion"] == "2026-07-28"
    assert params["_meta"]["rippleback"] == {"task_id": "t-1"}


def test_call_reads_an_sse_reply() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        request_id = json.loads(request.content)["id"]
        events = [
            {"jsonrpc": "2.0", "method": "notifications/progress", "params": {"progress": 1}},
            {"jsonrpc": "2.0", "id": request_id, "result": RESULT},
        ]
        text = "".join(f"event: message\r\ndata: {json.dumps(e)}\r\n\r\n" for e in events)
        return httpx2.Response(200, text=text, headers={"content-type": "text/event-stream"})

    assert run_caller(handler)["result"] == RESULT


@pytest.mark.parametrize(
    "response",
    [
        httpx2.Response(202),
        httpx2.Response(200, text="<html>", headers={"content-type": "application/json"}),
        httpx2.Response(200, json={"jsonrpc": "2.0", "id": 999, "result": RESULT}),
        httpx2.Response(500, text="boom", headers={"content-type": "text/plain"}),
    ],
)
def test_answers_without_the_response_raise_no_response(response: httpx2.Response) -> None:
    with pytest.raises(NoResponse):
        run_caller(lambda request: response)


class MockServer:
    """Enough of a 2026-07-28 server for the SDK client to list tools and for calls to land."""

    def __init__(self, call_errors: list[dict[str, Any]]) -> None:
        self.call_errors = call_errors
        self.lists = 0
        self.calls = 0

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        if body["method"] == "tools/list":
            self.lists += 1
            result = {
                "tools": [TOOL],
                "resultType": "complete",
                "ttlMs": 0,
                "cacheScope": "private",
            }
            return httpx2.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result})
        self.calls += 1
        if self.call_errors:
            error = self.call_errors.pop(0)
            return httpx2.Response(400, json={"jsonrpc": "2.0", "id": body["id"], "error": error})
        return httpx2.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": RESULT})


def run_pool(server: MockServer) -> Any:
    """The call's result, or the UpstreamError it raised (caught inside the running pool)."""

    async def run() -> Any:
        config = UpstreamConfig(name="mock", url="http://mock/mcp", trusted=True)
        pool = UpstreamPool([config], lambda _: httpx2.MockTransport(server))
        async with pool.running():
            await pool.start(ToolRegistry())
            try:
                return await pool.get("mock").call("store.get", {"key": "k"}, None)
            except UpstreamError as exc:
                return exc

    return anyio.run(run)


def test_header_mismatch_relists_and_resends_once() -> None:
    server = MockServer([{"code": -32020, "message": "Mcp-Param-Key missing"}])
    result = run_pool(server)
    assert result.structured_content == {"ok": True}
    assert (server.lists, server.calls) == (2, 2)


def test_a_second_header_mismatch_and_other_errors_are_raised() -> None:
    mismatch = {"code": -32020, "message": "Mcp-Param-Key missing"}
    twice = run_pool(MockServer([mismatch, mismatch]))
    assert isinstance(twice, UpstreamError) and twice.code is ErrorCode.UPSTREAM_UNAVAILABLE
    invalid = run_pool(MockServer([{"code": -32602, "message": "bad arguments"}]))
    assert isinstance(invalid, UpstreamError) and invalid.code is ErrorCode.INVALID
