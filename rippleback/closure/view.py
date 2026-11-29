"""The `LedgerView` read interface of contracts/strategy.md section 1, and the `ClosureView`
lookups `closure()` uses.

Read-only access to an exported log: no write methods, no clock, no network. A view is the event
bodies of one run in `log_range` (optionally only the epochs below a repair's epoch), plus a
version table for versions the events do not write (closure_spec.md section 2). Any
implementation of `ClosureView` (in memory, or backed by the ledger database) gives the same
damage set.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from rippleback.closure.events import LedgerEvent, TaskInput, TaskOutput, WriteOp
from rippleback.closure.refs import ObjRef


@dataclass(frozen=True, slots=True)
class VersionMeta:
    """What the view knows about one record version (contracts/strategy.md section 1): from its
    `write` event when the view holds it, otherwise from the version table (closure_spec.md
    section 2), where `writer_event_seq` is null for seeded state."""

    version: ObjRef
    record_key: str
    table: str
    op: WriteOp
    writer_event_seq: int | None
    epoch: int = 0


@dataclass(frozen=True, slots=True)
class Footprint:
    """What one task's events from a position on touched (closure_spec.md section 5.1).

    `found_present` and `found_absent` come from the task's `read` events: the keys in
    `record_keys` that a returned version belongs to, and those none does. Counts are per agent,
    effect kind and role.
    """

    writes: frozenset[tuple[str, str]]
    found_present: frozenset[str]
    found_absent: frozenset[str]
    messages: frozenset[tuple[str, int]]
    effects: frozenset[tuple[str, int]]
    spawns: frozenset[tuple[str, int]]


@dataclass(frozen=True, slots=True)
class VersionSite:
    """Where a version comes from, for rule R4(b): its table, its write operation and its write
    position. A version from the version table has `write_seq` 0: it counts as written before
    every event of the view."""

    table: str
    write_seq: int
    op: WriteOp


@dataclass(frozen=True, slots=True)
class VersionInfo:
    """A record version produced by a `write` event in the view."""

    ref: ObjRef
    record_key: str
    table: str
    op: WriteOp
    base_version: ObjRef | None
    write_seq: int
    task_id: str
    epoch: int


@dataclass(frozen=True, slots=True)
class EffectInfo:
    """An effect submitted in the view, with its release outcome if the view holds one."""

    ref: ObjRef
    task_id: str
    kind: str
    effect_class: str
    idempotency_key: str
    submit_seq: int
    hold_until: str | None
    amount_minor: int | None
    currency: str | None
    release_seq: int | None
    release_outcome: str | None


@dataclass(frozen=True, slots=True)
class TaskInfo:
    """What the view knows about one task.

    `role`, `config_version`, `parent_message` and `redo_of` come from the task's `task_start`
    event and are `None` when the view has none. `first_seq` and `last_seq` span the task's own
    events and are `None` for a task the view knows only as the child of a `spawn`;
    `spawned_at` lists the `seq` of every `spawn` event that produced it.
    """

    task_id: str
    agent_id: str | None
    role: str | None
    config_version: str | None
    parent_message: ObjRef | None
    redo_of: ObjRef | None
    first_seq: int | None
    last_seq: int | None
    started_seq: int | None
    ended_seq: int | None
    end_status: str | None
    spawned_at: tuple[int, ...]


class LedgerView(Protocol):
    """Read-only access to the event log of one run (one `log_range`), built for one repair epoch
    (contracts/strategy.md section 1)."""

    @property
    def epoch(self) -> int:
        """The repair epoch e the view is built for: it holds only events of epochs below e."""
        ...

    def version(self, version_ref: ObjRef) -> VersionMeta | None:
        """The version's table, operation and writer, or `None` if the view cannot place it."""
        ...

    def footprint(self, task_id: str, from_seq: int) -> Footprint:
        """The footprint of the task's logged events at or after `from_seq` (rule R5(b))."""
        ...

    def events_in_seq_order(self) -> Sequence[LedgerEvent]:
        """Every event of the view, in strictly increasing `seq` order."""
        ...

    def inputs_touching(self, ref: ObjRef) -> Sequence[TaskInput]:
        """Input events that `ref` taints directly if `ref` is in the damage set, by `seq`.

        These are the rows of closure_spec.md section 4 that name `ref` (key lookups, document and
        memory reads of it, queue claims whose `claimed` item it is, deliveries of it, tool results
        derived from it, task starts under it, predicate reads whose result set holds it), plus,
        for a version written in the view, every predicate read on the version's table that refers
        to a mutable field and is logged after the write (rule R4 case b). Revision 2.2 drops from
        case b the reads a clean tombstone of the version's key supersedes; whether a tombstone is
        clean depends on the damage set, so this form lists them and `closure()` removes them.
        """
        ...

    def outputs_after(self, task_id: str, seq: int) -> Sequence[TaskOutput]:
        """Output events of the task with `seq` strictly greater than `seq`, by `seq`."""
        ...

    def versions_of(self, record_key: str) -> Sequence[VersionInfo]:
        """Every version of the record written in the view, by write `seq`."""
        ...

    def live_version(self, record_key: str) -> VersionInfo | None:
        """The last version of the record written in the view (a tombstone if it was deleted)."""
        ...

    def effects_of(self, task_id: str) -> Sequence[EffectInfo]:
        """Effects the task submitted, by submit `seq`."""
        ...

    def task(self, task_id: str) -> TaskInfo | None:
        """The task, or `None` if no event in the view names it."""
        ...


class ClosureView(LedgerView, Protocol):
    """A `LedgerView` plus the lookups `closure()` uses to stage rule R4 by table instead of
    rebuilding phantom-reader lists per version, and to follow the base-version edge of R3(c).

    `inputs_touching(ref)` equals `direct_inputs(ref)` together with the R4(b) readers of
    `version_site(ref)`'s table logged after the write: every predicate read on the table when the
    version is a create or delete, otherwise those that refer to a mutable field. The staged form
    keeps the closure linear when many versions of one table are tainted.
    """

    def direct_inputs(self, ref: ObjRef) -> Sequence[TaskInput]:
        """Input events that name `ref` directly (closure_spec.md section 4), excluding the R4(b)
        phantom case: key/doc/memory reads returning `ref`, a queue claim of `ref`, a delivery of
        `ref`, a tool result (ok or error) derived from `ref`, a task start under `ref`, and
        predicate reads whose result set contains `ref` (rule R4 case a)."""
        ...

    def version_site(self, ref: ObjRef) -> VersionSite | None:
        """Table, write position and operation of a version written in the view or listed in the
        version table; `None` for anything else."""
        ...

    def predicate_reads(
        self, table: str, *, mutable_only: bool
    ) -> tuple[Sequence[int], Sequence[TaskInput]]:
        """The predicate reads on `table` (with `mutable_only`, those whose predicate refers to a
        mutable field), as parallel sequences of `seq` and input in increasing `seq` order."""
        ...

    def writes_based_on(self, ref: ObjRef) -> Sequence[TaskOutput]:
        """The writes rule R3(c) reaches from `ref`: epoch-0 writes whose `base_version` is `ref`,
        and repair writes (epoch 1 and above) whose `restored_from` is `ref`, by `seq`."""
        ...
