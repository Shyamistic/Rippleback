"""The footprint of a task's logged events, for the repair-time extension (rule R5(b),
closure_spec.md section 5.1 step 2, contracts/strategy.md `Footprint`).

Repair compares a redone suffix's footprint with the original suffix's, computed here from the
log. A `read` lists the keys it asked for in `record_keys` and the versions it returned in
`versions` (tools.md sections 4.1 and 4.2); a key counts as found present when a returned version
belongs to it and found absent otherwise, so a never-existing key is absent and a deleted key,
which returns its tombstone, is present (strategy.md: "record keys its reads returned a version
for"). A returned version is matched to its key through the view's version index; a version the
view cannot place is paired with the still unmatched keys in listed order.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable

from rippleback.closure.events import LedgerEvent
from rippleback.closure.refs import ObjRef
from rippleback.closure.view import Footprint


def footprint_of(
    events: Iterable[LedgerEvent], from_seq: int, key_of: Callable[[ObjRef], str | None]
) -> Footprint:
    """The footprint of `events` (one task's, in `seq` order) at or after `from_seq`."""
    writes: set[tuple[str, str]] = set()
    present: set[str] = set()
    absent: set[str] = set()
    messages: Counter[str] = Counter()
    effects: Counter[str] = Counter()
    spawns: Counter[str] = Counter()
    for event in events:
        if event.seq < from_seq:
            continue
        p = event.payload
        if event.kind == "write":
            writes.add((str(p["record_key"]), str(p["op"])))
        elif event.kind == "read" and p.get("primitive") != "queue_claim":
            found, missing = _read_keys(p.get("record_keys", ()), p.get("versions", ()), key_of)
            present |= found
            absent |= missing
        elif event.kind == "msg_send":
            messages[str(p["to_agent"])] += 1
        elif event.kind == "effect_submit":
            effects[str(p["kind"])] += 1
        elif event.kind == "spawn":
            spawns[str(p["role"])] += 1
    return Footprint(
        writes=frozenset(writes),
        found_present=frozenset(present),
        found_absent=frozenset(absent),
        messages=frozenset(messages.items()),
        effects=frozenset(effects.items()),
        spawns=frozenset(spawns.items()),
    )


def _read_keys(
    record_keys: object, versions: object, key_of: Callable[[ObjRef], str | None]
) -> tuple[set[str], set[str]]:
    keys = (
        [key for key in record_keys if isinstance(key, str)]
        if isinstance(record_keys, tuple)
        else []
    )
    returned = (
        [ref for ref in versions if isinstance(ref, str)] if isinstance(versions, tuple) else []
    )
    placed = {key_of(ref) for ref in returned}
    unplaced = sum(1 for ref in returned if key_of(ref) is None)
    found = {key for key in keys if key in placed}
    rest = [key for key in keys if key not in found]
    found.update(rest[:unplaced])
    return found, set(rest[unplaced:])
