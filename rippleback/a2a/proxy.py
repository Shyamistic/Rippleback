"""A2A mediation (W25): `message/send` to a peer agent becomes the gateway's `msg.send`.

An agent that talks A2A to another agent posts a JSON-RPC `message/send` to the gateway instead of
to the peer (the peer's agent card, served by the gateway, carries the gateway's URL). The proxy
turns it into one `msg.send` call by the sender's identity through `GatewayCore.call_tool`, so the
call goes through the same capture, policy chain and monitor and writes the same `tool_call`,
`msg_send` and `tool_result` events as a `msg.send` tool call. Message rows, and therefore the
closure, are identical for the two paths (plan section 3.12).

Supported: `message/send` with text parts. Anything else (`tasks/get`, streaming, file or data
parts) answers a JSON-RPC error; the proxy does not claim more than that. It is a small JSON-RPC
handler, not `a2a-sdk`: the project has no such dependency and the wire shape used is only the
`message/send` request and its `message` result of the A2A 0.3 specification.
"""

from __future__ import annotations

from typing import Any, Final

from rippleback.gateway.core import GatewayCore
from rippleback.gateway.tokens import AgentIdentity

PROTOCOL_VERSION: Final = "2026-07-28"
"""The MCP protocol version logged on the `msg.send` call the A2A request is mapped onto."""
A2A_VERSION: Final = "0.3.0"
METHOD_NOT_FOUND: Final = -32601
INVALID_PARAMS: Final = -32602
INVALID_REQUEST: Final = -32600
UPSTREAM_ERROR: Final = -32000


def _error(request_id: object, code: int, message: str, **data: object) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def agent_card(peer: str, url: str) -> dict[str, Any]:
    """The peer's card as the gateway serves it: its URL is the gateway's, so senders reach the
    gateway and never the peer."""
    return {
        "protocolVersion": A2A_VERSION,
        "name": peer,
        "description": f"Agent {peer}, reached through the Rippleback gateway.",
        "url": url,
        "version": "1",
        "capabilities": {"streaming": False, "pushNotifications": False},
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["text/plain"],
        "skills": [],
    }


class A2AProxy:
    def __init__(self, core: GatewayCore) -> None:
        self.core = core

    async def handle(
        self, identity: AgentIdentity, peer: str, request: dict[str, Any]
    ) -> dict[str, Any]:
        """The JSON-RPC response to `request`, sent by `identity` to the agent `peer`."""
        request_id = request.get("id")
        if request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
            return _error(request_id, INVALID_REQUEST, "not a JSON-RPC 2.0 request")
        if request["method"] != "message/send":
            return _error(request_id, METHOD_NOT_FOUND, f"{request['method']} is not supported")
        message = (request.get("params") or {}).get("message")
        parts = message.get("parts") if isinstance(message, dict) else None
        if not isinstance(parts, list) or not parts:
            return _error(request_id, INVALID_PARAMS, "message.parts is required")
        if any(not isinstance(p, dict) or p.get("kind") != "text" for p in parts):
            return _error(request_id, INVALID_PARAMS, "only text parts are supported")
        body = "\n".join(str(p.get("text", "")) for p in parts)
        result = await self.core.call_tool(
            identity,
            "msg.send",
            {"to": peer, "body": body},
            protocol_version=PROTOCOL_VERSION,
        )
        if result.is_error:
            data = result.structured_content if isinstance(result.structured_content, dict) else {}
            return _error(request_id, UPSTREAM_ERROR, "msg.send was refused", **data)
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "kind": "message",
                "messageId": str((message or {}).get("messageId", "")),
                "role": "agent",
                "parts": [{"kind": "text", "text": f"delivered to {peer}"}],
            },
        }
