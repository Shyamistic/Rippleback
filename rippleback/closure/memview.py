"""An in-memory `ClosureView` built from event bodies or from an exported bundle.

All indexes are built once in the constructor and frozen, so every view method is a dictionary
hit, a binary search or a slice: inputs by reference, predicate reads by `(table, seq)` for rule
R4 case b, writes by base version for rule R3(c), and outputs by `(task_id, seq)`. These are the
indexes plan section 3.7 names.

A view holds the events of one run, optionally only those of epochs below a repair's epoch
(closure_spec.md section 2), plus a version table for versions the events do not write.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

from rippleback.closure.bundle import BundleError, read_bundle, version_meta
from rippleback.closure.events import (
    JsonValue,
    LedgerEvent,
    MalformedEventError,
    TaskInput,
    TaskOutput,
    parse_event,
    task_input,
    task_output,
)
from rippleback.closure.footprint import footprint_of
from rippleback.closure.refs import InvalidRefError, ObjRef, check_ref
from rippleback.closure.view import (
    EffectInfo,
    Footprint,
    TaskInfo,
    VersionInfo,
    VersionMeta,
    VersionSite,
)

_EMPTY: tuple[tuple[int, ...], tuple[TaskInput, ...]] = ((), ())


class ViewError(ValueError):
    """The events cannot form a view: for example two events share a `seq`."""


@dataclass(slots=True)
class _TaskFacts:
    agent_id: str | None = None
    role: str | None = None
    config_version: str | None = None
    parent_message: ObjRef | None = None
    redo_of: ObjRef | None = None
    first_seq: int | None = None
    last_seq: int | None = None
    started_seq: int | None = None
    ended_seq: int | None = None
    end_status: str | None = None
    spawned_at: list[int] = field(default_factory=list)

    def saw(self, seq: int, agent_id: str | None) -> None:
        if self.first_seq is None:
            self.first_seq = seq
        self.last_seq = seq
        if self.agent_id is None:
            self.agent_id = agent_id


class InMemoryLedgerView:
    """A `ClosureView` over events held in memory.

    `below_epoch`, when given, keeps only events of epochs below it: the view of a repair in that
    epoch. `versions` is the version table; an entry for a version the events write is ignored,
    because the writing event is authoritative.
    """

    def __init__(
        self,
        events: Iterable[LedgerEvent],
        *,
        versions: Iterable[VersionMeta] = (),
        below_epoch: int | None = None,
    ) -> None:
        everything = sorted(events, key=lambda e: e.seq)
        for before, after in pairwise(everything):
            if before.seq == after.seq:
                raise ViewError(f"two events share seq {after.seq}")
        if below_epoch is None:
            below_epoch = 1 + max((e.epoch for e in everything), default=0)
        self._epoch = below_epoch
        self._events: tuple[LedgerEvent, ...] = tuple(
            e for e in everything if e.epoch < below_epoch
        )
        first_seq = everything[0].seq if everything else None
        self._meta: dict[ObjRef, VersionMeta] = {}
        self._key_of_version: dict[ObjRef, str] = {}
        self._task_events: dict[str, list[LedgerEvent]] = {}
        self._direct: dict[ObjRef, list[TaskInput]] = {}
        self._predicates: dict[tuple[str, bool], tuple[list[int], list[TaskInput]]] = {}
        self._site: dict[ObjRef, VersionSite] = {}
        self._based_on: dict[ObjRef, list[TaskOutput]] = {}
        self._writes: dict[ObjRef, list[VersionInfo]] = {}
        self._by_key: dict[str, list[VersionInfo]] = {}
        self._output_seqs: dict[str, list[int]] = {}
        self._outputs: dict[str, list[TaskOutput]] = {}
        self._effects: dict[str, list[EffectInfo]] = {}
        self._releases: dict[ObjRef, tuple[int, str]] = {}
        self._facts: dict[str, _TaskFacts] = {}
        for event in self._events:
            self._index(event)
        for meta in versions:
            self._key_of_version.setdefault(meta.version, meta.record_key)
            before_view = meta.writer_event_seq is None or (
                first_seq is not None and meta.writer_event_seq < first_seq
            )
            if before_view and meta.version not in self._site:
                self._site[meta.version] = VersionSite(meta.table, 0, meta.op)
                self._meta[meta.version] = meta
        self._frozen_predicates = {
            key: (tuple(seqs), tuple(reads)) for key, (seqs, reads) in self._predicates.items()
        }

    @classmethod
    def from_bodies(
        cls,
        bodies: Iterable[Mapping[str, object]],
        *,
        versions: Iterable[Mapping[str, object] | VersionMeta] = (),
        below_epoch: int | None = None,
    ) -> InMemoryLedgerView:
        """Build a view from event bodies and version-table rows, for example a closure test
        vector's `log` and `versions`."""
        metas = [row if isinstance(row, VersionMeta) else version_meta(row) for row in versions]
        return cls((parse_event(body) for body in bodies), versions=metas, below_epoch=below_epoch)

    @classmethod
    def from_bundle(cls, path: Path, *, below_epoch: int | None = None) -> InMemoryLedgerView:
        """Build a view from a bundle zip: `events.jsonl`, out-of-line payloads and the version
        table in `state/versions.jsonl` (contracts/bundle.md). Raises `BundleError`."""
        bodies, versions = read_bundle(path)
        return cls.from_bodies(bodies, versions=versions, below_epoch=below_epoch)

    # --- ClosureView --------------------------------------------------------------------------

    @property
    def epoch(self) -> int:
        """The repair epoch the view is for: `below_epoch`, or one more than the highest epoch
        in the events, the epoch the fence and the planner use (closure_spec.md section 2)."""
        return self._epoch

    def version(self, version_ref: ObjRef) -> VersionMeta | None:
        return self._meta.get(version_ref)

    def footprint(self, task_id: str, from_seq: int) -> Footprint:
        return footprint_of(self._task_events.get(task_id, ()), from_seq, self._key_of_version.get)

    def events_in_seq_order(self) -> Sequence[LedgerEvent]:
        return self._events

    def direct_inputs(self, ref: ObjRef) -> Sequence[TaskInput]:
        return tuple(self._direct.get(ref, ()))

    def version_site(self, ref: ObjRef) -> VersionSite | None:
        return self._site.get(ref)

    def predicate_reads(
        self, table: str, *, mutable_only: bool
    ) -> tuple[Sequence[int], Sequence[TaskInput]]:
        return self._frozen_predicates.get((table, mutable_only), _EMPTY)

    def writes_based_on(self, ref: ObjRef) -> Sequence[TaskOutput]:
        return tuple(self._based_on.get(ref, ()))

    def inputs_touching(self, ref: ObjRef) -> Sequence[TaskInput]:
        """Direct readers of `ref` and, for a version with a site, the R4(b) predicate reads of
        its table logged after its write. `closure()` uses the staged methods above and, from
        revision 2.2, drops the readers that a clean tombstone of the version's key supersedes;
        this is the strategy.md `LedgerView` form for other callers, before that refinement."""
        direct = self._direct.get(ref, [])
        site = self._site.get(ref)
        if site is None:
            return tuple(direct)
        mutable_only = site.op == "update"
        seqs, reads = self.predicate_reads(site.table, mutable_only=mutable_only)
        merged = {inp.seq: inp for inp in direct}
        for inp in reads[bisect_right(seqs, site.write_seq) :]:
            merged.setdefault(inp.seq, inp)
        return tuple(merged[seq] for seq in sorted(merged))

    def outputs_after(self, task_id: str, seq: int) -> Sequence[TaskOutput]:
        seqs = self._output_seqs.get(task_id)
        if seqs is None:
            return ()
        return tuple(self._outputs[task_id][bisect_right(seqs, seq) :])

    def versions_of(self, record_key: str) -> Sequence[VersionInfo]:
        return tuple(self._by_key.get(record_key, ()))

    def live_version(self, record_key: str) -> VersionInfo | None:
        versions = self._by_key.get(record_key)
        return versions[-1] if versions else None

    def effects_of(self, task_id: str) -> Sequence[EffectInfo]:
        effects = self._effects.get(task_id, [])
        return tuple(self._with_release(effect) for effect in effects)

    def task(self, task_id: str) -> TaskInfo | None:
        facts = self._facts.get(task_id)
        if facts is None:
            return None
        return TaskInfo(
            task_id=task_id,
            agent_id=facts.agent_id,
            role=facts.role,
            config_version=facts.config_version,
            parent_message=facts.parent_message,
            redo_of=facts.redo_of,
            first_seq=facts.first_seq,
            last_seq=facts.last_seq,
            started_seq=facts.started_seq,
            ended_seq=facts.ended_seq,
            end_status=facts.end_status,
            spawned_at=tuple(facts.spawned_at),
        )

    # --- indexing -----------------------------------------------------------------------------

    def _index(self, event: LedgerEvent) -> None:
        inp = task_input(event)
        out = task_output(event) if inp is None else None
        if inp is not None:
            self._task_events.setdefault(inp.task_id, []).append(event)
            self._index_input(event, inp)
        elif out is not None:
            self._task_events.setdefault(out.task_id, []).append(event)
            self._index_output(event, out)
        elif event.kind in ("task_end", "effect_release"):
            self._index_lifecycle(event)
        elif event.task_id is not None:
            self._fact(event.task_id).saw(event.seq, event.agent_id)

    def _index_input(self, event: LedgerEvent, inp: TaskInput) -> None:
        for ref in dict.fromkeys(inp.refs):
            self._direct.setdefault(ref, []).append(inp)
        if inp.kind == "predicate_read" and inp.table is not None:
            for mutable_only in (False, True) if inp.phantom else (False,):
                seqs, reads = self._predicates.setdefault((inp.table, mutable_only), ([], []))
                seqs.append(inp.seq)
                reads.append(inp)
        facts = self._fact(inp.task_id)
        facts.saw(event.seq, event.agent_id)
        if event.kind == "task_start":
            p = event.payload
            facts.started_seq = event.seq
            facts.role = _opt_str(p, "role")
            facts.config_version = _opt_str(p, "config_version")
            facts.parent_message = _opt_ref(p, "parent_message", event.seq)
            facts.redo_of = _opt_ref(p, "redo_of", event.seq)

    def _index_output(self, event: LedgerEvent, out: TaskOutput) -> None:
        self._output_seqs.setdefault(out.task_id, []).append(out.seq)
        self._outputs.setdefault(out.task_id, []).append(out)
        self._fact(out.task_id).saw(event.seq, event.agent_id)
        if out.kind == "write":
            self._index_write(event, out)
        elif out.kind == "effect_submit":
            self._effects.setdefault(out.task_id, []).append(_effect(event, out))
        elif out.kind == "spawn":
            self._fact(out.product.split(":", 1)[1]).spawned_at.append(out.seq)

    def _index_write(self, event: LedgerEvent, out: TaskOutput) -> None:
        assert out.table is not None and out.record_key is not None and out.op is not None
        version = VersionInfo(
            ref=out.product,
            record_key=out.record_key,
            table=out.table,
            op=out.op,
            base_version=out.base_version,
            write_seq=out.seq,
            task_id=out.task_id,
            epoch=event.epoch,
        )
        self._writes.setdefault(out.product, []).append(version)
        self._by_key.setdefault(out.record_key, []).append(version)
        self._site[out.product] = VersionSite(out.table, out.seq, out.op)
        self._meta[out.product] = VersionMeta(
            out.product, out.record_key, out.table, out.op, out.seq, event.epoch
        )
        self._key_of_version[out.product] = out.record_key
        source = out.base_version if out.epoch == 0 else out.restored_from
        if source is not None:
            self._based_on.setdefault(source, []).append(out)

    def _index_lifecycle(self, event: LedgerEvent) -> None:
        p = event.payload
        if event.kind == "task_end":
            task = _opt_ref(p, "task", event.seq)
            task_id = task.split(":", 1)[1] if task is not None else event.task_id
            if task_id is not None:
                facts = self._fact(task_id)
                facts.saw(event.seq, event.agent_id)
                facts.ended_seq = event.seq
                facts.end_status = _opt_str(p, "status")
            return
        effect = _opt_ref(p, "effect", event.seq)
        if effect is not None:
            self._releases[effect] = (event.seq, _opt_str(p, "outcome") or "")

    def _fact(self, task_id: str) -> _TaskFacts:
        facts = self._facts.get(task_id)
        if facts is None:
            facts = self._facts[task_id] = _TaskFacts()
        return facts

    def _with_release(self, effect: EffectInfo) -> EffectInfo:
        release = self._releases.get(effect.ref)
        if release is None:
            return effect
        return EffectInfo(
            ref=effect.ref,
            task_id=effect.task_id,
            kind=effect.kind,
            effect_class=effect.effect_class,
            idempotency_key=effect.idempotency_key,
            submit_seq=effect.submit_seq,
            hold_until=effect.hold_until,
            amount_minor=effect.amount_minor,
            currency=effect.currency,
            release_seq=release[0],
            release_outcome=release[1],
        )


def _effect(event: LedgerEvent, out: TaskOutput) -> EffectInfo:
    p = event.payload
    amount = p.get("amount_minor")
    return EffectInfo(
        ref=out.product,
        task_id=out.task_id,
        kind=_opt_str(p, "kind") or "",
        effect_class=_opt_str(p, "class") or "",
        idempotency_key=_opt_str(p, "idempotency_key") or "",
        submit_seq=out.seq,
        hold_until=_opt_str(p, "hold_until"),
        amount_minor=amount if isinstance(amount, int) and not isinstance(amount, bool) else None,
        currency=_opt_str(p, "currency"),
        release_seq=None,
        release_outcome=None,
    )


def _opt_str(p: Mapping[str, JsonValue], key: str) -> str | None:
    value = p.get(key)
    return value if isinstance(value, str) else None


def _opt_ref(p: Mapping[str, JsonValue], key: str, seq: int) -> ObjRef | None:
    value = p.get(key)
    if value is None:
        return None
    try:
        return check_ref(value)
    except InvalidRefError as exc:
        raise MalformedEventError(f"event {seq}: {key}: {exc}") from exc


__all__ = ["BundleError", "InMemoryLedgerView", "ViewError"]
