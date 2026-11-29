"""Response cache keyed on the full request (W18).

The key is the hash of the canonical effective request (`ChatRequest.key`). The value is the exact
bytes the proxy returned the first time, so a replay is byte-identical to the original, which is
what twins and redo need. With a directory the cache survives a restart: each entry is two
content-addressed files, `<key>.req.json` (the request) and `<key>.res.json` (the response bytes).
"""

from __future__ import annotations

import os
from pathlib import Path


class ResponseCache:
    def __init__(self, directory: str | None = None) -> None:
        self._memory: dict[str, bytes] = {}
        self._dir = Path(directory) if directory else None
        if self._dir is not None:
            self._dir.mkdir(parents=True, exist_ok=True)

    def __len__(self) -> int:
        return len(self._memory) if self._dir is None else len(list(self._dir.glob("*.res.json")))

    def get(self, key: str) -> bytes | None:
        hit = self._memory.get(key)
        if hit is not None or self._dir is None:
            return hit
        path = self._dir / f"{key}.res.json"
        if not path.is_file():
            return None
        data = path.read_bytes()
        self._memory[key] = data
        return data

    def put(self, key: str, request: bytes, response: bytes) -> None:
        self._memory[key] = response
        if self._dir is None:
            return
        for suffix, data in (("req", request), ("res", response)):
            target = self._dir / f"{key}.{suffix}.json"
            if target.exists():
                continue
            temporary = target.with_suffix(".tmp")
            temporary.write_bytes(data)
            os.replace(temporary, target)
