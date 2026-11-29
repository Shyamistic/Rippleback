"""The agent-side client for the proxy (W18).

An agent holds only its task token and the proxy's address. `chat` returns the completion, or a
`LimitReached` the caller can show. `chat_or` is the pattern for mode L1: try the model, and when
the cap says no, run the scripted path so the agent keeps working.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

import httpx2

from .types import LimitReached, Refused


class ProxyClient:
    def __init__(self, base_url: str, token: str, client: httpx2.AsyncClient | None = None) -> None:
        self._base = base_url.rstrip("/")
        self._token = token
        self._client = client or httpx2.AsyncClient(timeout=httpx2.Timeout(120.0))

    async def chat(self, body: dict[str, Any]) -> dict[str, Any] | LimitReached | Refused:
        response = await self._client.post(
            f"{self._base}/v1/chat/completions",
            content=json.dumps(body),
            headers={"authorization": f"Bearer {self._token}", "content-type": "application/json"},
        )
        data = response.json()
        if response.status_code == 200:
            return dict(data)
        error = data.get("error", {})
        if error.get("code") == "limit_reached":
            return LimitReached(
                str(error["message"]),
                int(error.get("cap_minor", 0)),
                int(error.get("spent_minor", 0)),
                str(error.get("currency", "USD")),
            )
        return Refused(response.status_code, str(error.get("code")), str(error.get("message")))

    async def chat_or[T](
        self,
        body: dict[str, Any],
        use: Callable[[dict[str, Any]], T],
        scripted: Callable[[], Awaitable[T]],
    ) -> T:
        """Use the model's answer, or run the scripted path when the cap says no."""
        result = await self.chat(body)
        if isinstance(result, dict):
            return use(result)
        return await scripted()

    async def aclose(self) -> None:
        await self._client.aclose()
