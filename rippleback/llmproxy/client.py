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
        try:
            response = await self._client.post(
                f"{self._base}/v1/chat/completions",
                content=json.dumps(body),
                headers={
                    "authorization": f"Bearer {self._token}",
                    "content-type": "application/json",
                },
            )
            data = response.json()
        except (httpx2.HTTPError, ValueError) as failure:
            # The proxy itself cannot be reached or answered nonsense: the caller falls back.
            return Refused(
                503, "proxy_unreachable", f"the LLM proxy did not answer: {failure!r}"[:200]
            )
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

    async def deliver(self, texts: list[str]) -> int:
        """Report content the gateway delivered to this task, so the hygiene check sees it.
        Returns how many texts the proxy recorded; 0 when the proxy is unreachable or refuses.
        """
        try:
            response = await self._client.post(
                f"{self._base}/v1/payloads",
                content=json.dumps({"texts": texts}),
                headers={
                    "authorization": f"Bearer {self._token}",
                    "content-type": "application/json",
                },
                timeout=httpx2.Timeout(5.0),
            )
        except httpx2.HTTPError:
            return 0
        if response.status_code != 200:
            return 0
        return int(response.json().get("recorded", 0))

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
