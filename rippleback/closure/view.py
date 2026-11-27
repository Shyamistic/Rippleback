"""The `LedgerView` read interface of contracts/strategy.md section 1.

Read-only access to an exported log: no write methods, no clock, no network. `closure()` uses only
`events_in_seq_order`, `inputs_touching` and `outputs_after`, so any implementation of this
protocol (in memory, or backed by the ledger database) gives the same damage set.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from rippleback.closure.events import LedgerEvent, TaskInput, TaskOutput, WriteOp
from rippleback.closure.refs import ObjRef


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
    """Read-only access to the event log of one run (one `log_range`)."""

    def events_in_seq_order(self) -> Sequence[LedgerEvent]:
        """Every event of the view, in strictly increasing `seq` order."""
        ...

    def inputs_touching(self, ref: ObjRef) -> Sequence[TaskInput]:
        """Input events that `ref` taints directly if `ref` is in the damage set, by `seq`.

        These are the rows of closure_spec.md section 4 that name `ref` (key lookups, document and
        memory reads of it, queue claims whose `claimed` item it is, deliveries of it, tool results
        derived from it, task starts under it, predicate reads whose result set holds it), plus,
        for a version written in the view, every predicate read on the version's table that refers
        to a mutable field and is logged after the write (rule R4 case b).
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
    """A `LedgerView` plus the three lookups `closure()` uses to stage rule R4 by table instead of
    rebuilding phantom-reader lists per version. `inputs_touching(ref)` equals
    `direct_inputs(ref)` together with the phantom reads of `version_site(ref)`'s table; the staged
    form keeps the closure linear when many versions of one table are tainted.
    """

    def direct_inputs(self, ref: ObjRef) -> Sequence[TaskInput]:
        """Input events that name `ref` directly (closure_spec.md section 4), excluding the R4(b)
        phantom case: key/doc/memory reads returning `ref`, a queue claim of `ref`, a delivery of
        `ref`, a tool result derived from `ref`, a task start under `ref`, and predicate reads whose
        result set contains `ref` (rule R4 case a)."""
        ...

    def version_site(self, ref: ObjRef) -> tuple[str, int] | None:
        """`(table, write_seq)` if `ref` is a record version written in the view, else `None`."""
        ...

    def phantom_predicate_reads(self, table: str) -> tuple[Sequence[int], Sequence[TaskInput]]:
        """The predicate reads on `table` that refer to a mutable field (the R4(b) candidates),
        as parallel sequences of `seq` and input, both in increasing `seq` order."""
        ...
