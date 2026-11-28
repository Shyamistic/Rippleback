"""The damage-set preview for the demo slice: W06's closure over the slice's own ledger.

`get_damage_graph` with roots computes C(roots) with `rippleback.closure` (closure_spec.md
revision 2) over every event the slice has recorded. An `agent:<id>` root stands for the agent's
configuration version, which taints every task the agent ran (decision D00-08), so the set is the
agent's own work and everything other agents built on it. The slice has no repair planner (W08)
yet, so the preview applies the `rippleback` rules of contracts/strategy.md section 2 to the damage
set and says so (decision OPS-13). The view is built in a worker thread and reused until the
ledger head moves.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from rippleback.closure import (
    DamageSet,
    EffectInfo,
    InMemoryLedgerView,
    UnresolvedRootError,
    VersionMeta,
    closure,
    parse_event,
)

from ..envelope import JsonObject

MAX_NODES: Final = 150
MAX_CHARS: Final = 55_000
PREVIEW_BASIS: Final = (
    "The damage set is Rippleback's closure over the recorded ledger. The preview counts apply "
    "the damage-led repair rules of contracts/strategy.md to it; the repair planner will "
    "replace them when repair lands."
)

EventLoader = Callable[[], Sequence[Mapping[str, object]]]


class UnknownRootError(ValueError):
    """A root names nothing the slice's ledger knows."""

    def __init__(self, root: str) -> None:
        super().__init__(root)
        self.root = root


@dataclass(frozen=True)
class SliceFacts:
    """Snapshots taken on the event loop: refs the log knows, seeded versions, live versions."""

    generation: int
    head_seq: int
    known_refs: frozenset[str]
    seeded_versions: Mapping[str, str]
    live_versions: frozenset[str]


class DamagePreview:
    """C(roots) over the slice ledger, with the view cached per (generation, head)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._key: tuple[int, int] | None = None
        self._view: InMemoryLedgerView | None = None

    def graph(self, roots: Sequence[str], facts: SliceFacts, load: EventLoader) -> JsonObject:
        for root in roots:
            if root not in facts.known_refs and root not in facts.seeded_versions:
                raise UnknownRootError(root)
        view = self._view_for(facts, load)
        try:
            damage = closure(roots, view)
        except UnresolvedRootError:
            raise UnknownRootError(roots[0]) from None
        return render(damage, view, facts)

    def _view_for(self, facts: SliceFacts, load: EventLoader) -> InMemoryLedgerView:
        key = (facts.generation, facts.head_seq)
        with self._lock:
            if self._view is None or self._key != key:
                versions = [
                    VersionMeta(
                        version=version,
                        record_key=record_key,
                        table=record_key.split(":", 1)[0],
                        op="create",
                        writer_event_seq=None,
                    )
                    for version, record_key in facts.seeded_versions.items()
                ]
                events = [parse_event(event) for event in load()]
                self._view = InMemoryLedgerView(events, versions=versions)
                self._key = key
            return self._view


def render(damage: DamageSet, view: InMemoryLedgerView, facts: SliceFacts) -> JsonObject:
    """The contract's `get_damage_graph` shape, bounded to MAX_NODES nodes and MAX_CHARS."""
    nodes: list[JsonObject] = []
    edges: list[JsonObject] = []
    for member in damage.members:
        via = member.via
        if via is not None:
            edge = {"from": via.from_ref, "to": member.ref, "rule": member.rule}
            edges.append({**edge, "event_seq": via.event_seq})
        if len(nodes) < MAX_NODES:
            nodes.append(
                {
                    "ref": member.ref,
                    "kind": member.ref.split(":", 1)[0],
                    "rule": member.rule,
                    "via": None
                    if via is None
                    else {"from": via.from_ref, "event_seq": via.event_seq},
                    "tainted": True,
                    "fault_only": member.fault_only,
                }
            )
    result: JsonObject = {
        "roots": list(damage.roots),
        "nodes": nodes,
        "edges": [edge for edge in edges if edge["to"] in {node["ref"] for node in nodes}],
        "preview": preview(damage, view, facts),
        "preview_basis": PREVIEW_BASIS,
        "members_total": len(damage),
        "truncated": len(damage) > len(nodes),
        "damage_set_hash": damage.damage_set_hash,
    }
    while len(json.dumps(result, separators=(",", ":"))) > MAX_CHARS and len(nodes) > 1:
        del nodes[max(1, len(nodes) * 3 // 4) :]
        kept = {node["ref"] for node in nodes}
        result["edges"] = [edge for edge in edges if edge["to"] in kept]
        result["truncated"] = True
    return result


def preview(damage: DamageSet, view: InMemoryLedgerView, facts: SliceFacts) -> dict[str, int]:
    """strategy.md section 2, `rippleback`: per damaged record restore or tombstone, per tainted
    effect cancel (held), compensate (released, compensable) or open an item (released,
    irreversible), per tainted task redo or cancel (fault-only)."""
    counts = {
        "restore": 0,
        "tombstone": 0,
        "cancel_effect": 0,
        "compensate_effect": 0,
        "redo_task": 0,
        "cancel_task": 0,
        "open_item": 0,
        "keep_untouched": 0,
    }
    created_by_damage: dict[str, bool] = {}
    effects: dict[str, EffectInfo] = {}
    for member in damage.members:
        kind, ident = member.ref.split(":", 1)
        if kind == "version":
            meta = view.version(member.ref)
            if meta is not None:
                history = view.versions_of(meta.record_key)
                created = bool(history) and history[0].op == "create" and history[0].ref in damage
                created_by_damage[meta.record_key] = created
        elif kind == "task":
            counts["cancel_task" if member.fault_only else "redo_task"] += 1
            for effect in view.effects_of(ident):
                effects[effect.ref] = effect
    for created in created_by_damage.values():
        counts["tombstone" if created else "restore"] += 1
    for ref, effect in effects.items():
        if ref not in damage:
            continue
        if effect.release_outcome is None:
            counts["cancel_effect"] += 1
        elif effect.release_outcome == "executed":
            reversible = effect.effect_class in ("reversible", "compensable")
            counts["compensate_effect" if reversible else "open_item"] += 1
    counts["keep_untouched"] = sum(1 for version in facts.live_versions if version not in damage)
    return counts
