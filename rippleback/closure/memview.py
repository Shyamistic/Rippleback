"""An in-memory `LedgerView` built from event bodies or from an exported bundle.

All indexes are built once in the constructor, so every view method is a dictionary hit or a
binary search: `inputs_touching` by reference and by `(table, seq)` for rule R4 case b, and
`outputs_after` by `(task_id, seq)`. These are the three indexes plan section 3.7 names.
"""

from __future__ import annotations

import json
import zipfile
from bisect import bisect_right
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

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
from rippleback.closure.refs import InvalidRefError, ObjRef, check_ref
from rippleback.closure.view import EffectInfo, TaskInfo, VersionInfo


class ViewError(ValueError):
    """The events cannot form a view: for example two events share a `seq`."""


class BundleError(ViewError):
    """An exported bundle cannot be read as a view."""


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
    """A `LedgerView` over a list of events held in memory."""

    def __init__(self, events: Iterable[LedgerEvent]) -> None:
        ordered = sorted(events, key=lambda e: e.seq)
        for before, after in pairwise(ordered):
            if before.seq == after.seq:
                raise ViewError(f"two events share seq {after.seq}")
        self._events: tuple[LedgerEvent, ...] = tuple(ordered)
        self._direct: dict[ObjRef, list[TaskInput]] = {}
        self._phantom_seqs: dict[str, list[int]] = {}
        self._phantom: dict[str, list[TaskInput]] = {}
        self._site: dict[ObjRef, tuple[str, int]] = {}
        self._writes: dict[ObjRef, list[VersionInfo]] = {}
        self._by_key: dict[str, list[VersionInfo]] = {}
        self._output_seqs: dict[str, list[int]] = {}
        self._outputs: dict[str, list[TaskOutput]] = {}
        self._effects: dict[str, list[EffectInfo]] = {}
        self._releases: dict[ObjRef, tuple[int, str]] = {}
        self._facts: dict[str, _TaskFacts] = {}
        for event in self._events:
            self._index(event)

    @classmethod
    def from_bodies(cls, bodies: Iterable[Mapping[str, object]]) -> InMemoryLedgerView:
        """Build a view from event bodies, for example a closure test vector's `log`."""
        return cls(parse_event(body) for body in bodies)

    @classmethod
    def from_bundle(cls, path: Path) -> InMemoryLedgerView:
        """Build a view from `events.jsonl` in a bundle zip (contracts/bundle.md section 1).

        An event whose `payload_ref` is set takes its payload from `payloads/<sha256>.json`.
        This reads the bundle and nothing else; it does not verify digests or the chain.
        """
        try:
            with zipfile.ZipFile(path) as bundle:
                names = set(bundle.namelist())
                if "events.jsonl" not in names:
                    raise BundleError(f"{path}: no events.jsonl")
                bodies: list[Mapping[str, object]] = []
                text = bundle.read("events.jsonl").decode("utf-8")
                for number, line in enumerate(text.splitlines(), start=1):
                    if not line.strip():
                        continue
                    body = json.loads(line)
                    if not isinstance(body, dict):
                        raise BundleError(f"{path}: events.jsonl line {number} is not an object")
                    ref = body.get("payload_ref")
                    if ref is not None:
                        member = _payload_member(ref)
                        if member not in names:
                            raise BundleError(f"{path}: missing {member} for line {number}")
                        body = {**body, "payload": json.loads(bundle.read(member))}
                    bodies.append(body)
        except (OSError, zipfile.BadZipFile, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BundleError(f"{path}: {exc}") from exc
        return cls.from_bodies(bodies)

    # --- LedgerView ---------------------------------------------------------------------------

    def events_in_seq_order(self) -> Sequence[LedgerEvent]:
        return self._events

    def direct_inputs(self, ref: ObjRef) -> Sequence[TaskInput]:
        return tuple(self._direct.get(ref, ()))

    def version_site(self, ref: ObjRef) -> tuple[str, int] | None:
        return self._site.get(ref)

    def phantom_predicate_reads(self, table: str) -> tuple[Sequence[int], Sequence[TaskInput]]:
        return tuple(self._phantom_seqs.get(table, ())), tuple(self._phantom.get(table, ()))

    def inputs_touching(self, ref: ObjRef) -> Sequence[TaskInput]:
        """Direct readers of `ref` and, if `ref` is a version written in the view, the R4(b)
        phantom predicate reads of its table logged after it. `closure()` uses the staged methods
        above instead; this is kept for the strategy.md `LedgerView` interface and ad-hoc callers.
        """
        direct = self._direct.get(ref, [])
        site = self._site.get(ref)
        if site is None:
            return tuple(direct)
        table, write_seq = site
        seqs = self._phantom_seqs.get(table)
        if seqs is None:
            return tuple(direct)
        readers = self._phantom[table][bisect_right(seqs, write_seq) :]
        merged = {inp.seq: inp for inp in direct}
        for inp in readers:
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
            self._index_input(event, inp)
        elif out is not None:
            self._index_output(event, out)
        elif event.kind in ("task_end", "effect_release"):
            self._index_lifecycle(event)
        elif event.task_id is not None:
            self._fact(event.task_id).saw(event.seq, event.agent_id)

    def _index_input(self, event: LedgerEvent, inp: TaskInput) -> None:
        for ref in dict.fromkeys(inp.refs):
            self._direct.setdefault(ref, []).append(inp)
        if inp.phantom and inp.table is not None:
            self._phantom_seqs.setdefault(inp.table, []).append(inp.seq)
            self._phantom.setdefault(inp.table, []).append(inp)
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
            self._site[out.product] = (out.table, out.seq)
        elif out.kind == "effect_submit":
            self._effects.setdefault(out.task_id, []).append(_effect(event, out))
        elif out.kind == "spawn":
            self._fact(out.product.split(":", 1)[1]).spawned_at.append(out.seq)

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


def _payload_member(ref: object) -> str:
    if not isinstance(ref, str) or not ref:
        raise BundleError(f"payload_ref must be a non-empty string, got {ref!r}")
    name = ref.removeprefix("payloads/").removesuffix(".json")
    return f"payloads/{name}.json"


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
