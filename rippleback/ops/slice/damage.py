"""The damage-set preview for the demo slice: W06's closure over the slice's own ledger.

`get_damage_graph` with roots computes C(roots) with `rippleback.closure` (closure_spec.md
revision 2) over every event the slice has recorded. An `agent:<id>` root stands for the agent's
configuration version, which taints every task the agent ran (decision D00-08), so the set is the
agent's own work and everything other agents built on it. The slice has no repair planner (W08)
yet, so the preview applies the `rippleback` rules of contracts/strategy.md section 2 to the damage
set and says so (decision OPS-13).

Building the view costs time in proportion to the log (about 50 ms per 5,000 events), the closure
itself a few milliseconds. The view is built in a worker thread from events parsed once at append
time, and reused for up to VIEW_MAX_AGE_S while the ledger grows, so concurrent calls do not each
rebuild it; `as_of_seq` names the last event a result covers. A root newer than the view rebuilds
it at once.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from rippleback.closure import (
    DamageSet,
    EffectInfo,
    InMemoryLedgerView,
    LedgerEvent,
    UnresolvedRootError,
    VersionMeta,
    closure,
)

from ..envelope import JsonObject

MAX_NODES: Final = 150
MAX_CHARS: Final = 55_000
VIEW_MAX_AGE_S: Final = 2.0
PREVIEW_BASIS: Final = (
    "The damage set is Rippleback's closure over the recorded ledger. The preview counts apply "
    "the damage-led repair rules of contracts/strategy.md to it; the repair planner will "
    "replace them when repair lands."
)

EventLoader = Callable[[], Sequence[LedgerEvent]]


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
    """C(roots) over the slice ledger. One view per world, reused for up to `max_age_s`."""

    def __init__(
        self,
        *,
        max_age_s: float = VIEW_MAX_AGE_S,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self._lock = threading.Lock()
        self._max_age = max_age_s
        self._now = now
        self._view: InMemoryLedgerView | None = None
        self._generation = -1
        self._as_of = 0
        self._built_at = 0.0

    def graph(self, roots: Sequence[str], facts: SliceFacts, load: EventLoader) -> JsonObject:
        for root in roots:
            if root not in facts.known_refs and root not in facts.seeded_versions:
                raise UnknownRootError(root)
        view, as_of = self._view_for(facts, load, fresh=False)
        try:
            damage = closure(roots, view)
        except UnresolvedRootError:
            if as_of >= facts.head_seq:
                raise UnknownRootError(roots[0]) from None
            view, as_of = self._view_for(facts, load, fresh=True)
            try:
                damage = closure(roots, view)
            except UnresolvedRootError:
                raise UnknownRootError(roots[0]) from None
        result = render(damage, view, facts)
        result["as_of_seq"] = as_of
        return result

    def _view_for(
        self, facts: SliceFacts, load: EventLoader, *, fresh: bool
    ) -> tuple[InMemoryLedgerView, int]:
        with self._lock:
            now = self._now()
            current = self._view is not None and self._generation == facts.generation
            recent = self._as_of >= facts.head_seq or now - self._built_at < self._max_age
            if fresh or not (current and recent):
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
                events = load()
                self._view = InMemoryLedgerView(events, versions=versions)
                self._generation = facts.generation
                self._as_of = events[-1].seq if events else 0
                self._built_at = now
            assert self._view is not None
            return self._view, self._as_of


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
