"""Canonical form of a generated log, to test the symmetry reduction (X12b).

``normalize`` renames tasks (and their agents and contexts), keys, tables, documents and
configurations by first appearance and sorts the lists that are sets. Two logs are the same up to
renaming exactly when their normal forms are equal, so the set of normal forms of the unreduced
enumeration (any unused id may be chosen) must equal the set of normal forms of the reduced one,
and must equal the reduced enumeration itself.
"""

from __future__ import annotations

import json
import re
from typing import Any

_TOKEN = re.compile(r"(?<![A-Za-z0-9])([TAXKBDC])(\d+)(?![0-9])")
_CLASS = {"T": "t", "A": "t", "X": "t", "K": "k", "B": "b", "D": "d", "C": "c"}
_SETS = {"record_keys", "versions", "result_versions", "derived_from", "documents", "fields", "mutable_fields"}


def normalize(events: list[dict[str, Any]], vtab: list[dict[str, Any]]) -> str:
    """Tied first appearances (two new keys in one read) are ordered by the number of the first
    version of each key, which is a counter and so canonical."""
    maps: dict[str, dict[str, int]] = {c: {} for c in "tkbdc"}
    first: dict[str, int] = {}
    for v in vtab:
        first.setdefault(v["record_key"], int(v["version_id"].split(":v")[1]))
    for e in events:
        if e["kind"] == "write":
            first.setdefault(e["payload"]["record_key"], int(e["payload"]["version"].split(":v")[1]))
    events = [
        {**e, "payload": {**e["payload"], "record_keys": sorted(e["payload"]["record_keys"], key=lambda k: first.get(k, 10**9))}}
        if "record_keys" in e["payload"]
        else e
        for e in events
    ]

    def sub(text: str) -> str:
        def one(m: re.Match[str]) -> str:
            cls = _CLASS[m.group(1)]
            seen = maps[cls]
            n = seen.setdefault(m.group(2), len(seen))
            return f"{m.group(1)}{n}"

        return _TOKEN.sub(one, text)

    def walk(x: Any, key: str = "") -> Any:
        if isinstance(x, dict):
            return {k: walk(x[k], k) for k in sorted(x)}
        if isinstance(x, list):
            out = [walk(v, key) for v in x]
            return sorted(out, key=json.dumps) if key in _SETS and key != "record_keys" else out
        if isinstance(x, str):
            return sub(x)
        return x

    return json.dumps([walk(events), walk(vtab)], sort_keys=True)
