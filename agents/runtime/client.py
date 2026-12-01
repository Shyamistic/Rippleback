"""The only client path available to an agent task: MCP Streamable HTTP."""

from __future__ import annotations

import json
from contextlib import AsyncExitStack
from dataclasses import dataclass
from types import TracebackType
from typing import Any

from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client
from mcp_types import Implementation


class GatewayToolError(RuntimeError):
    """A tool returned one of the gateway's explicit error codes."""

    def __init__(self, tool: str, code: str, message: str) -> None:
        super().__init__(f"{tool}: {code}: {message}")
        self.tool = tool
        self.code = code
        self.message = message


@dataclass(frozen=True)
class GatewayConnection:
    """The complete agent network configuration: one URL and one bearer token."""

    url: str
    bearer_token: str

    def __post_init__(self) -> None:
        if not self.url:
            raise ValueError("gateway URL is required")
        if not self.bearer_token:
            raise ValueError("gateway bearer token is required")


class GatewaySession:
    """One MCP session, created and destroyed for one task context."""

    def __init__(self, connection: GatewayConnection) -> None:
        self._connection = connection
        self._stack = AsyncExitStack()
        self._session: ClientSession | None = None

    async def __aenter__(self) -> GatewaySession:
        try:
            await self._open()
        except BaseException as error:
            # `__aexit__` does not run when `__aenter__` raises. Unwind here, in this task and in
            # last-in-first-out order, or the transport's task group stays entered and anyio
            # later fails in whatever runs next ("exit a cancel scope that isn't the current
            # task's current cancel scope").
            self._session = None
            await self._stack.__aexit__(type(error), error, error.__traceback__)
            raise
        return self

    async def _open(self) -> None:
        http_client = create_mcp_http_client(
            headers={"Authorization": f"Bearer {self._connection.bearer_token}"}
        )
        await self._stack.enter_async_context(http_client)
        read_stream, write_stream = await self._stack.enter_async_context(
            streamable_http_client(self._connection.url, http_client=http_client)
        )
        session = ClientSession(
            read_stream,
            write_stream,
            client_info=Implementation(name="rippleback-agent", version="0.1.0"),
        )
        await self._stack.enter_async_context(session)
        await session.initialize()
        await session.list_tools()
        self._session = session

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> bool:
        self._session = None
        return await self._stack.__aexit__(exc_type, exc_value, traceback)

    async def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Call one gateway tool and return only the tool payload."""
        session = self._session
        if session is None:
            raise RuntimeError("gateway session is not open")
        result = await session.call_tool(name, arguments)
        payload = _decode_result(result)
        error = payload.get("error")
        if isinstance(error, str):
            raise GatewayToolError(name, error, str(payload.get("message", "tool failed")))
        return payload


def _decode_result(result: object) -> dict[str, Any]:
    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        return structured
    for content in getattr(result, "content", []):
        text = getattr(content, "text", None)
        if isinstance(text, str):
            decoded = json.loads(text)
            if isinstance(decoded, dict):
                return decoded
    raise RuntimeError("gateway returned a non-object tool result")
