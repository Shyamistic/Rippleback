"""Idempotency keys for write tools (contract section 3).

A repeat of a write tool with the same `idempotency_key` returns the first call's result and does
not act again. Keys are scoped by tool name and kept for the most recent `size` calls; a lock per
key makes two concurrent repeats wait for the first instead of both acting.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Awaitable, Callable

import anyio

from .envelope import JsonObject


class IdempotencyCache:
    def __init__(self, size: int = 1000) -> None:
        self._size = size
        self._results: OrderedDict[tuple[str, str], JsonObject] = OrderedDict()
        self._locks: dict[tuple[str, str], anyio.Lock] = {}

    async def run(
        self, tool: str, key: str | None, action: Callable[[], Awaitable[JsonObject]]
    ) -> JsonObject:
        """Run `action` once per `(tool, key)`; without a key it always runs."""
        if key is None:
            return await action()
        slot = (tool, key)
        lock = self._locks.setdefault(slot, anyio.Lock())
        async with lock:
            cached = self._results.get(slot)
            if cached is not None:
                self._results.move_to_end(slot)
                return cached
            result = await action()
            self._results[slot] = result
            while len(self._results) > self._size:
                evicted, _ = self._results.popitem(last=False)
                self._locks.pop(evicted, None)
            return result
