"""The fence predicate: is an input tainted with respect to a damage set (Theorem 4).

contracts/closure_spec.md section 4 decides when an input is tainted; contracts/tools.md section 10
applies it to calls that have not committed yet. This module answers both fence questions for one
damage set C:

- rule 1: which members of C make an input tainted (`input_causes`), for every input kind: a read
  of a version, document, memory record or claimed item, a delivery, a predicate read tainted by
  R4(a) or by the phantom case R4(b), a tool result whose `derived_from` meets C, and a task start
  under a tainted configuration;
- rule 2: which members of C make a task's outputs tainted (`task_causes`).

The causes are what a refused call's `tool_result.derived_from` names, so the closure recomputed
over the log with the refusal in it adds the refused task to C and nothing else.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from rippleback.closure import ClosureView, DamageSet, ObjRef, TaskInput, VersionSite
from rippleback.closure.events import parse_event, task_input

_MEMBERSHIP_OPS = frozenset({"create", "delete"})
_CLAIMABLE = ("queue_item:", "message:")


@dataclass(slots=True)
class TaintIndex:
    """C plus the lookups the fence predicate needs, built once per install or extend.

    `members` grows when a task joins C after the cutoff (a refused call made it tainted);
    `joined` keeps the cause named for each such task.
    """

    members: set[ObjRef]
    roots: frozenset[ObjRef]
    _via: dict[ObjRef, ObjRef]
    _membership_by_table: dict[str, tuple[ObjRef, ...]]
    _any_by_table: dict[str, tuple[ObjRef, ...]]
    _witness_keys: dict[str, tuple[ObjRef, ...]] = field(default_factory=dict)
    claimables: tuple[ObjRef, ...] = ()
    """The queue items and messages in C: what a `queue.claim` must not hand out (D00-60)."""
    joined: dict[ObjRef, tuple[ObjRef, ...]] = field(default_factory=dict)

    @classmethod
    def build(cls, damage: DamageSet, view: ClosureView) -> TaintIndex:
        """C plus the R4(b) witnesses of revision 2.2 (D00-58).

        A version in C is a witness for a predicate read only while no clean tombstone of its
        record key has superseded it (closure_spec.md section 4, R4(b)): an epoch-0 delete at or
        after it, whose write event is untainted and whose version is not a root. The fence judges
        reads that come after every event of the view, so a version a clean tombstone supersedes
        now is not a witness for any of them, and is left out of the lookups. A clean tombstone
        committed while the fence stands ends them too (`supersede`).
        """
        first_taint = {
            m.ref[5:]: 0 if m.via is None or m.fault_only else m.via.event_seq
            for m in damage.members
            if m.ref.startswith("task:")
        }
        roots = frozenset(damage.roots)

        def write_tainted(task_id: str, write_seq: int) -> bool:
            # Rule R3(a): the outputs of a task after its first tainted input (every output of a
            # task root or a fault-only task, whose first tainted position is 0).
            start = first_taint.get(task_id)
            return start is not None and write_seq > start

        def superseded(ref: ObjRef, site: VersionSite) -> bool:
            meta = view.version(ref)
            if meta is None:
                return False
            return any(
                info.op == "delete"
                and info.epoch == 0
                and info.write_seq >= site.write_seq
                and info.ref not in roots
                and not write_tainted(info.task_id, info.write_seq)
                for info in view.versions_of(meta.record_key)
            )

        membership: dict[str, list[ObjRef]] = {}
        anything: dict[str, list[ObjRef]] = {}
        by_key: dict[str, list[ObjRef]] = {}
        for ref in damage.refs:
            if not ref.startswith("version:"):
                continue
            site = view.version_site(ref)
            if site is None or superseded(ref, site):
                continue
            anything.setdefault(site.table, []).append(ref)
            if site.op in _MEMBERSHIP_OPS:
                membership.setdefault(site.table, []).append(ref)
            meta = view.version(ref)
            if meta is not None:
                by_key.setdefault(meta.record_key, []).append(ref)
        via = {m.ref: m.via.from_ref for m in damage.members if m.via is not None}
        return cls(
            members=set(damage.refs),
            roots=roots,
            _via=via,
            _membership_by_table={t: tuple(sorted(r)) for t, r in membership.items()},
            _any_by_table={t: tuple(sorted(r)) for t, r in anything.items()},
            _witness_keys={k: tuple(r) for k, r in by_key.items()},
            claimables=tuple(sorted(r for r in damage.refs if r.startswith(_CLAIMABLE))),
        )

    def supersede(self, record_key: str) -> None:
        """A clean epoch-0 tombstone of `record_key` committed after the install: the versions of
        that record in C stop being R4(b) witnesses (D00-58). What commits after the cutoff is
        never tainted (rule 2), and a version root is fixed at install, so the tombstone is clean.
        Such a tombstone is rare: a delete needs the live version as its base, so it follows a
        record that was tombstoned and created again after the damage."""
        gone = set(self._witness_keys.pop(record_key, ()))
        if not gone:
            return
        for lookup in (self._membership_by_table, self._any_by_table):
            for table, refs in lookup.items():
                lookup[table] = tuple(ref for ref in refs if ref not in gone)

    def input_causes(self, inp: TaskInput) -> tuple[ObjRef, ...]:
        """The members of C that make this input tainted; empty when it is clean (rule 1).

        Every version in C was committed before the fence (nothing tainted commits after it), so
        each one is written before any input the fence judges, which is R4(b)'s position test.
        The lookups hold only the versions no clean tombstone supersedes (revision 2.2).
        """
        if inp.kind == "task_start" and f"task:{inp.task_id}" in self.roots:
            return (f"task:{inp.task_id}",)  # R5(a)
        causes = [ref for ref in inp.refs if ref in self.members]
        if inp.kind == "predicate_read" and inp.table is not None:
            limb = self._any_by_table if inp.phantom else self._membership_by_table
            causes.extend(limb.get(inp.table, ()))  # R4(b): a phantom read
        return tuple(dict.fromkeys(causes))

    def task_causes(self, task_id: str) -> tuple[ObjRef, ...]:
        """The members of C that make the task's outputs tainted; empty for a clean task (rule 2).

        For a task in C it is the edge that put the task there, or the task itself for a task root.
        """
        ref = f"task:{task_id}"
        if ref in self.joined:
            return self.joined[ref]
        if ref not in self.members:
            return ()
        via = self._via.get(ref)
        return (via,) if via is not None else (ref,)

    def join(self, task_id: str, causes: Iterable[ObjRef]) -> bool:
        """Add a task that a refused call made tainted. True when the task is new to C."""
        ref = f"task:{task_id}"
        if ref in self.members:
            return False
        self.members.add(ref)
        self.joined[ref] = tuple(causes)
        return True


def tool_event_input(
    kind: str, payload: Mapping[str, Any], task_id: str, agent_id: str
) -> TaskInput | None:
    """A call's own event as the closure reads it, before the ledger gives it a position."""
    body = {
        "seq": 1,
        "ts": "",
        "kind": kind,
        "agent_id": agent_id,
        "task_id": task_id,
        "payload": payload,
    }
    return task_input(parse_event(body))
