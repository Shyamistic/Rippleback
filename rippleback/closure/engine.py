"""`closure(roots, view)`: the least fixed point of rules R1 to R4 (contracts/closure_spec.md).

The function is pure: it reads the view through `ClosureView` and nothing else, and the same roots
over the same events give the same damage set, attributions included.

It runs in two phases.

1. **Reachability (fixed point, decision D00-12).** A worklist of newly added references. Expanding
   a reference taints the input events that name it directly (`direct_inputs`); if the reference is
   a record version written in the view, it also stages rule R4 case b for that version's table:
   every predicate read on the table that refers to a mutable field and is logged after the write
   becomes tainted. R4 is staged per table (closure_spec.md section 5 allows this), with a coverage
   pointer per table, so each phantom predicate read is tainted at most once however many versions
   of the table enter C. A tainted input puts its task in C and taints every output of the task
   logged after it (R2); a tainted output puts its product in C (R3); a tainted `spawn` marks the
   child fault-only (decision D00-11), which taints all of the child's outputs. Each reference is
   expanded once and each event is tainted once, so the result is the least fixed point whatever
   order the worklist runs in, and the work is linear in the log plus the taint incidences.
2. **Attribution (decision D00-13).** Over the rule applications that hold at the fixed point, each
   member keeps the one with the smallest `via_seq`, then rule order R1 < R2 < R3 < R4, then
   `via_from` in ASCII order. Computing attribution after the fixed point makes it independent of
   iteration order. For a tainted predicate read the cause is the ASCII-smallest tainted version in
   its result set (R4 case a) or tainted version of its table written before it (R4 case b).
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import deque
from collections.abc import Iterable

from rippleback.closure.damage import RULE_RANK, DamageSet, LogRange, Member, Rule, Via
from rippleback.closure.events import TaskInput, TaskOutput
from rippleback.closure.refs import ObjRef, check_ref
from rippleback.closure.view import ClosureView

_ALL_OUTPUTS = 0
"""`first_taint` of a fault-only task: every output (seq >= 1) is after it."""


def _task_ref(task_id: str) -> ObjRef:
    """`task:<task_id>` without re-validating; every `task_id` here came from a parsed event."""
    return "task:" + task_id


def closure(roots: Iterable[ObjRef], view: ClosureView) -> DamageSet:
    """Compute C(roots) over `view`. Raises `InvalidRefError` for a malformed root."""
    root_refs = tuple(sorted({check_ref(root) for root in roots}))
    state = _Closure(view, root_refs)
    state.run()
    return state.damage_set()


class _Closure:
    def __init__(self, view: ClosureView, roots: tuple[ObjRef, ...]) -> None:
        self.view = view
        self.roots = roots
        self.members: set[ObjRef] = set(roots)
        self.worklist: deque[ObjRef] = deque(roots)
        self.tainted_inputs: dict[int, TaskInput] = {}
        self.tainted_outputs: dict[int, TaskOutput] = {}
        self.first_taint: dict[str, int] = {}
        self.fault_only: set[str] = set()
        self.table_cover: dict[str, int] = {}

    # --- phase 1: reachability ----------------------------------------------------------------

    def run(self) -> None:
        while self.worklist:
            self._expand(self.worklist.popleft())

    def _expand(self, ref: ObjRef) -> None:
        for inp in self.view.direct_inputs(ref):
            self._taint_input(inp)
        site = self.view.version_site(ref)
        if site is not None:
            self._stage_phantom(*site)

    def _stage_phantom(self, table: str, write_seq: int) -> None:
        seqs, readers = self.view.phantom_predicate_reads(table)
        if not readers:
            return
        low = bisect_right(seqs, write_seq)
        high = self.table_cover.get(table, len(readers))
        if low >= high:
            return
        for inp in readers[low:high]:
            self._taint_input(inp)
        self.table_cover[table] = low

    def _taint_input(self, inp: TaskInput) -> None:
        if inp.seq in self.tainted_inputs:
            return
        self.tainted_inputs[inp.seq] = inp
        self._add(_task_ref(inp.task_id))
        self._lower_first_taint(inp.task_id, inp.seq)

    def _add(self, ref: ObjRef) -> None:
        if ref not in self.members:
            self.members.add(ref)
            self.worklist.append(ref)

    def _lower_first_taint(self, task_id: str, seq: int) -> None:
        previous = self.first_taint.get(task_id)
        if previous is not None and previous <= seq:
            return
        self.first_taint[task_id] = seq
        self._taint_outputs(task_id, seq, previous)

    def _taint_outputs(self, task_id: str, after_seq: int, done_after: int | None) -> None:
        for out in self.view.outputs_after(task_id, after_seq):
            if done_after is not None and out.seq > done_after:
                break
            if out.seq in self.tainted_outputs:
                continue
            self.tainted_outputs[out.seq] = out
            self._add(out.product)
            if out.kind == "spawn":
                self._mark_fault_only(out.product.split(":", 1)[1])

    def _mark_fault_only(self, task_id: str) -> None:
        if task_id in self.fault_only:
            return
        self.fault_only.add(task_id)
        self._lower_first_taint(task_id, _ALL_OUTPUTS)

    # --- phase 2: attribution -----------------------------------------------------------------

    def damage_set(self) -> DamageSet:
        _, table_seqs, table_min = self._tainted_versions_by_table()
        best: dict[ObjRef, tuple[int, int, ObjRef, bool]] = {}

        def offer(ref: ObjRef, seq: int, rule: Rule, via_from: ObjRef, is_p2: bool) -> None:
            candidate = (seq, RULE_RANK[rule], via_from, is_p2)
            current = best.get(ref)
            if current is None or candidate[:3] < current[:3]:
                best[ref] = candidate

        for seq, inp in self.tainted_inputs.items():
            target = _task_ref(inp.task_id)
            if inp.kind == "predicate_read":
                cause = self._predicate_cause(inp, table_seqs, table_min)
                offer(target, seq, "R4", cause, False)
            else:
                cause = min(ref for ref in inp.refs if ref in self.members)
                offer(target, seq, "R2", cause, inp.is_queue_claim)
        for seq, out in self.tainted_outputs.items():
            offer(out.product, seq, "R3", _task_ref(out.task_id), False)

        return self._build(best)

    def _tainted_versions_by_table(
        self,
    ) -> tuple[dict[str, list[ObjRef]], dict[str, list[int]], dict[str, list[ObjRef]]]:
        """Tainted record versions grouped by table, sorted by write `seq`, with a running
        ASCII-minimum reference so an R4(b) cause lookup is a binary search."""
        by_table: dict[str, list[tuple[int, ObjRef]]] = {}
        for ref in self.members:
            if not ref.startswith("version:"):
                continue
            site = self.view.version_site(ref)
            if site is not None:
                by_table.setdefault(site[0], []).append((site[1], ref))
        versions: dict[str, list[ObjRef]] = {}
        seqs: dict[str, list[int]] = {}
        prefix_min: dict[str, list[ObjRef]] = {}
        for table, entries in by_table.items():
            entries.sort()
            seqs[table] = [write_seq for write_seq, _ in entries]
            versions[table] = [ref for _, ref in entries]
            running: list[ObjRef] = []
            smallest: ObjRef | None = None
            for ref in versions[table]:
                smallest = ref if smallest is None or ref < smallest else smallest
                running.append(smallest)
            prefix_min[table] = running
        return versions, seqs, prefix_min

    def _predicate_cause(
        self,
        inp: TaskInput,
        table_seqs: dict[str, list[int]],
        table_min: dict[str, list[ObjRef]],
    ) -> ObjRef:
        causes = [ref for ref in inp.refs if ref in self.members]  # R4 case a
        seqs = table_seqs.get(inp.table or "")
        if seqs is not None:
            index = bisect_left(seqs, inp.seq)
            if index > 0:
                causes.append(table_min[inp.table or ""][index - 1])  # R4 case b
        return min(causes)

    def _build(self, best: dict[ObjRef, tuple[int, int, ObjRef, bool]]) -> DamageSet:
        root_set = set(self.roots)
        members: list[Member] = []
        for ref in self.members:
            fault_only = ref.startswith("task:") and ref[5:] in self.fault_only
            if ref in root_set:
                members.append(Member(ref, "R1", None, fault_only=fault_only))
                continue
            seq, rank, via_from, is_p2 = best[ref]
            rule = _RANK_RULE[rank]
            members.append(
                Member(
                    ref,
                    rule,
                    Via(via_from, seq),
                    fault_only=fault_only,
                    refinement="P2" if is_p2 else None,
                )
            )
        members.sort(key=_presentation_order)
        events = self.view.events_in_seq_order()
        log_range = LogRange(events[0].seq, events[-1].seq) if events else None
        return DamageSet(roots=self.roots, members=tuple(members), log_range=log_range)


_RANK_RULE: dict[int, Rule] = {rank: rule for rule, rank in RULE_RANK.items()}


def _presentation_order(member: Member) -> tuple[int, int, ObjRef]:
    if member.via is None:
        return (0, 0, member.ref)
    return (1, member.via.event_seq, member.ref)
