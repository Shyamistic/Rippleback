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

from rippleback.closure import ClosureView, DamageSet, ObjRef, TaskInput
from rippleback.closure.events import parse_event, task_input

_MEMBERSHIP_OPS = frozenset({"create", "delete"})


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
    joined: dict[ObjRef, tuple[ObjRef, ...]] = field(default_factory=dict)

    @classmethod
    def build(cls, damage: DamageSet, view: ClosureView) -> TaintIndex:
        membership: dict[str, list[ObjRef]] = {}
        anything: dict[str, list[ObjRef]] = {}
        for ref in damage.refs:
            if not ref.startswith("version:"):
                continue
            site = view.version_site(ref)
            if site is None:
                continue
            anything.setdefault(site.table, []).append(ref)
            if site.op in _MEMBERSHIP_OPS:
                membership.setdefault(site.table, []).append(ref)
        via = {m.ref: m.via.from_ref for m in damage.members if m.via is not None}
        return cls(
            members=set(damage.refs),
            roots=frozenset(damage.roots),
            _via=via,
            _membership_by_table={t: tuple(sorted(r)) for t, r in membership.items()},
            _any_by_table={t: tuple(sorted(r)) for t, r in anything.items()},
        )

    def input_causes(self, inp: TaskInput) -> tuple[ObjRef, ...]:
        """The members of C that make this input tainted; empty when it is clean (rule 1).

        Every version in C was committed before the fence (nothing tainted commits after it), so
        each one is written before any input the fence judges, which is R4(b)'s position test.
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
