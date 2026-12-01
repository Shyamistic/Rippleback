"""The gateway's own report of what it delivered to each task, for the context-hygiene check (W16).

An agent can report its payloads to the proxy (`POST /v1/payloads`), but a faulty or compromised
agent can simply not. So the gateway reports too: this policy hook sees every tool result after
capture and queues it for the proxy's admin route `POST /admin/payloads`, under the task the result
was delivered to. The agents' own reports stay as a cross-check. The hook never changes a decision
and never waits for the proxy: results are queued and sent by a background task in batches, and a
proxy that is down only costs reports (counted in `failed`), not calls.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping

import httpx2

from rippleback.gateway.policy import CallView, Decision, ResultView, TaskView

MIN_CHARS = 16
MAX_BATCH_TEXTS = 400


def texts_of(value: object) -> list[str]:
    """The whole result as canonical JSON, and every string in it long enough to compare."""
    texts = [json.dumps(value, sort_keys=True)]

    def walk(item: object) -> None:
        if isinstance(item, str):
            if len(item) >= MIN_CHARS:
                texts.append(item)
        elif isinstance(item, dict):
            for inner in item.values():
                walk(inner)
        elif isinstance(item, list | tuple):
            for inner in item:
                walk(inner)

    walk(value)
    return texts


class PayloadReportHook:
    def __init__(
        self,
        proxy_url: str,
        admin_token: str,
        *,
        client: httpx2.AsyncClient | None = None,
        flush_s: float = 0.2,
    ) -> None:
        self._url = proxy_url.rstrip("/") + "/admin/payloads"
        self._auth = {"authorization": f"Bearer {admin_token}"}
        self._client = client or httpx2.AsyncClient(timeout=httpx2.Timeout(5.0))
        self._flush_s = flush_s
        self._pending: dict[str, list[str]] = {}
        self._worker: asyncio.Task[None] | None = None
        self.sent = 0
        self.failed = 0

    async def start(self, task: TaskView) -> Decision:
        return Decision()

    async def pre(self, call: CallView) -> Decision:
        return Decision()

    async def post(self, call: CallView, result: ResultView) -> Decision:
        if not result.is_error:
            self._pending.setdefault(call.task_id, []).extend(texts_of(result.result))
            if self._worker is None or self._worker.done():
                self._worker = asyncio.get_running_loop().create_task(self._send_loop())
        return Decision()

    async def flush(self) -> None:
        pending, self._pending = self._pending, {}
        for task_id, texts in pending.items():
            for start in range(0, len(texts), MAX_BATCH_TEXTS):
                await self._post(task_id, texts[start : start + MAX_BATCH_TEXTS])

    async def _post(self, task_id: str, texts: list[str]) -> None:
        try:
            response = await self._client.post(
                self._url, json={"task_id": task_id, "texts": texts}, headers=self._auth
            )
            ok = response.status_code == 200
        except httpx2.HTTPError:
            ok = False
        if ok:
            self.sent += len(texts)
        else:
            self.failed += len(texts)

    async def _send_loop(self) -> None:
        while self._pending:
            await asyncio.sleep(self._flush_s)
            await self.flush()

    async def aclose(self) -> None:
        await self.flush()
        await self._client.aclose()


def from_env(env: Mapping[str, str]) -> PayloadReportHook | None:
    """The hook, when the proxy's address and admin token are both configured."""
    url, token = env.get("RB_LLMPROXY_URL"), env.get("RB_LLMPROXY_ADMIN_TOKEN")
    return PayloadReportHook(url, token) if url and token else None
