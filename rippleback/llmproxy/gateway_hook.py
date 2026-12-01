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
import queue
import threading
import time
import urllib.request
from collections.abc import Mapping

from rippleback.gateway.policy import CallView, Decision, ResultView, TaskView

MIN_CHARS = 16
MAX_BATCH_TEXTS = 400
MAX_RESULT_CHARS = 40_000


def texts_of(value: object) -> list[str]:
    """The whole result as canonical JSON, and every string in it long enough to compare."""
    whole = json.dumps(value, sort_keys=True)
    texts = [whole]
    if len(whole) > MAX_RESULT_CHARS:  # a very large answer: its pieces are reported, not the whole
        texts = []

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
    """`post` only queues a reference to the result. A daemon thread serialises and sends in
    batches, so the gateway's event loop does none of that work (a first version that did it on the
    loop raised the gateway's own p95 per call from about 7 ms to about 36 ms)."""

    def __init__(self, proxy_url: str, admin_token: str, *, flush_s: float = 0.5) -> None:
        self._url = proxy_url.rstrip("/") + "/admin/payloads"
        self._token = admin_token
        self._flush_s = flush_s
        self._queue: queue.SimpleQueue[tuple[str, object] | None] = queue.SimpleQueue()
        self._thread = threading.Thread(target=self._run, name="payload-reporter", daemon=True)
        self._started = False
        self.sent = 0
        self.failed = 0

    async def start(self, task: TaskView) -> Decision:
        return Decision()

    async def pre(self, call: CallView) -> Decision:
        return Decision()

    async def post(self, call: CallView, result: ResultView) -> Decision:
        if not result.is_error:
            if not self._started:
                self._started = True
                self._thread.start()
            self._queue.put((call.task_id, result.result))
        return Decision()

    def _run(self) -> None:
        stopping = False
        while not stopping:
            batch: dict[str, list[str]] = {}
            try:
                item = self._queue.get(timeout=self._flush_s)
            except queue.Empty:
                continue
            deadline = time.monotonic() + self._flush_s
            while True:
                if item is None:
                    stopping = True
                    break
                batch.setdefault(item[0], []).extend(texts_of(item[1]))
                try:
                    item = self._queue.get(timeout=max(0.0, deadline - time.monotonic()))
                except queue.Empty:
                    break
            for task_id, texts in batch.items():
                for start in range(0, len(texts), MAX_BATCH_TEXTS):
                    self._post(task_id, texts[start : start + MAX_BATCH_TEXTS])

    def _post(self, task_id: str, texts: list[str]) -> None:
        request = urllib.request.Request(
            self._url,
            data=json.dumps({"task_id": task_id, "texts": texts}).encode(),
            headers={"authorization": f"Bearer {self._token}", "content-type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                ok = response.status == 200
        except (OSError, ValueError):
            ok = False
        if ok:
            self.sent += len(texts)
        else:
            self.failed += len(texts)

    async def aclose(self) -> None:
        """Send what is queued, then stop the thread."""
        if self._started:
            self._queue.put(None)
            await asyncio.get_running_loop().run_in_executor(None, self._thread.join, 10)


def from_env(env: Mapping[str, str]) -> PayloadReportHook | None:
    """The hook, when the proxy's address and admin token are both configured."""
    url, token = env.get("RB_LLMPROXY_URL"), env.get("RB_LLMPROXY_ADMIN_TOKEN")
    return PayloadReportHook(url, token) if url and token else None
