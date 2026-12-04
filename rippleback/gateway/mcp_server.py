"""The MCP server agents talk to (plan section 3.1).

Built on the SDK's low-level `Server` and its Streamable HTTP session manager, stateless and with
JSON responses, so one endpoint answers 2026-07-28 requests (no handshake, version in `_meta`) and
legacy clients up to 2025-11-25 (initialize handshake, version in the MCP-Protocol-Version
header). The revision each call used is `ctx.protocol_version`, which the core writes into
`tool_call.protocol_version`.

The agent's identity is established before the MCP layer runs (agent_api.py) and travels in the
ASGI scope under `IDENTITY_KEY`.
"""

from __future__ import annotations

from typing import Any, Final

import mcp_types as types
from mcp import MCPError
from mcp.server import Server, ServerRequestContext
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import INVALID_REQUEST

from .core import GatewayCore
from .tokens import AgentIdentity

IDENTITY_KEY: Final = "rippleback.identity"
INSTRUCTIONS: Final = (
    "Rippleback gateway. Every tool call is recorded with the versions it read and wrote. "
    "Errors carry an RB_* code in structuredContent.error; retryable codes say so."
)


def identity_of(ctx: ServerRequestContext[Any]) -> AgentIdentity:
    request = ctx.request
    scope = getattr(request, "scope", None)
    identity = scope.get(IDENTITY_KEY) if isinstance(scope, dict) else None
    if not isinstance(identity, AgentIdentity):
        raise MCPError(code=INVALID_REQUEST, message="unauthenticated request")
    return identity


def build_mcp_server(core: GatewayCore) -> Server[Any]:
    async def list_tools(
        ctx: ServerRequestContext[Any], params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        identity = identity_of(ctx)
        return types.ListToolsResult(
            tools=await core.list_tools_for(identity, ctx.protocol_version)
        )

    async def call_tool(
        ctx: ServerRequestContext[Any], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        identity = identity_of(ctx)
        meta = dict(params.meta) if params.meta else None
        return await core.call_tool(
            identity,
            params.name,
            params.arguments or {},
            protocol_version=ctx.protocol_version,
            request_meta=meta,
        )

    server: Server[Any] = Server(
        "rippleback-gateway",
        version="0.1.0",
        instructions=INSTRUCTIONS,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
        get_tool_input_schema=core.registry.input_schema,
    )
    # The SDK's OpenTelemetry middleware is a no-op without an exporter but still costs time on
    # every request; the gateway logs calls itself.
    server.middleware = []
    return server


def build_session_manager(server: Server[Any]) -> StreamableHTTPSessionManager:
    # Host and Origin are checked by the agent API itself; the token is what authenticates.
    return StreamableHTTPSessionManager(
        app=server,
        json_response=True,
        stateless=True,
        security_settings=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
