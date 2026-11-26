"""`closure(roots, view)`: the least fixed point of rules R1 to R4 (contracts/closure_spec.md).

The function is pure: it reads the view through `LedgerView` and nothing else, and the same roots
over the same events give the same damage set, attributions included.

It runs in two phases.

1. **Fixed point (decision D00-12).** A worklist of newly added references. For each one, every
   input event it touches (`LedgerView.inputs_touching`, which includes the predicate reads that
   rule R4 case b reaches) becomes tainted; a tainted input puts its task in C (R2, or R4 for a
   predicate read) and taints every output of the task logged after it. A tainted output puts its
   product in C (R3); a tainted `spawn` makes the child fault-only, which taints all of the
   child's outputs (R3, decision D00-11). A `queue_claim` read is touched only by its claimed item
   (Proposition 2). Each reference is expanded once and each output is tainted once, so the
   result is the least fixed point whatever order the worklist runs in, and the work is linear in
   the number of (reference, input) incidences.
2. **Attribution (decision D00-13).** Over every rule application that holds at the fixed point,
   each member keeps the one with the smallest `via_seq`, then rule order R1 < R2 < R3 < R4, then
   `via_from` in ASCII order. Roots are R1 with no edge. Computing attribution after the fixed
   point, not while iterating, is what makes it independent of iteration order.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable

from rippleback.closure.damage import RULE_RANK, DamageSet, LogRange, Member, Rule, Via
from rippleback.closure.events import TaskInput, TaskOutput
from rippleback.closure.refs import ObjRef, check_ref, task_ref
from rippleback.closure.view import LedgerView

_ALL_OUTPUTS = 0
"""`first_taint` of a fault-only task: every output (seq >= 1) is after it."""


def closure(roots: Iterable[ObjRef], view: LedgerView) -> DamageSet:
    """Compute C(roots) over `view`. Raises `InvalidRefError` for a malformed root."""
    root_refs = tuple(sorted({check_ref(root) for root in roots}))
    state = _FixedPoint(view, root_refs)
    state.run()
    return state.damage_set()


class _FixedPoint:
    def __init__(self, view: LedgerView, roots: tuple[ObjRef, ...]) -> None:
        self.view = view
        self.roots = roots
        self.members: set[ObjRef] = set(roots)
        self.refs_to_expand: deque[ObjRef] = deque(roots)
        self.output_jobs: deque[tuple[str, int, int | None]] = deque()
        self.tainted_inputs: dict[int, TaskInput] = {}
        self.min_cause: dict[int, ObjRef] = {}
        self.first_taint: dict[str, int] = {}
        self.fault_only: set[str] = set()
        self.tainted_outputs: dict[int, TaskOutput] = {}

    # --- phase 1 ------------------------------------------------------------------------------

    def run(self) -> None:
        while self.refs_to_expand or self.output_jobs:
            while self.output_jobs:
                self._taint_outputs(*self.output_jobs.popleft())
            if self.refs_to_expand:
                self._expand(self.refs_to_expand.popleft())

    def _add(self, ref: ObjRef) -> None:
        if ref not in self.members:
            self.members.add(ref)
            self.refs_to_expand.append(ref)

    def _expand(self, ref: ObjRef) -> None:
        for inp in self.view.inputs_touching(ref):
            cause = self.min_cause.get(inp.seq)
            if cause is None or ref < cause:
                self.min_cause[inp.seq] = ref
            if inp.seq in self.tainted_inputs:
                continue
            self.tainted_inputs[inp.seq] = inp
            self._add(task_ref(inp.task_id))
            self._lower_first_taint(inp.task_id, inp.seq)

    def _lower_first_taint(self, task_id: str, seq: int) -> None:
        """Outputs of the task after `seq` are tainted (R2). Only the outputs between the new and
        the previous first tainted input still need work."""
        previous = self.first_taint.get(task_id)
        if previous is not None and previous <= seq:
            return
        self.first_taint[task_id] = seq
        self.output_jobs.append((task_id, seq, previous))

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

    # --- phase 2 ------------------------------------------------------------------------------

    def damage_set(self) -> DamageSet:
        best: dict[ObjRef, tuple[int, int, ObjRef, Rule, bool]] = {}

        def offer(ref: ObjRef, seq: int, rule: Rule, via_from: ObjRef, p2: bool) -> None:
            candidate = (seq, RULE_RANK[rule], via_from, rule, p2)
            current = best.get(ref)
            if current is None or candidate[:3] < current[:3]:
                best[ref] = candidate

        for seq, inp in self.tainted_inputs.items():
            rule: Rule = "R4" if inp.kind == "predicate_read" else "R2"
            offer(task_ref(inp.task_id), seq, rule, self.min_cause[seq], inp.is_queue_claim)
        for seq, out in self.tainted_outputs.items():
            offer(out.product, seq, "R3", task_ref(out.task_id), False)

        root_set = set(self.roots)
        members: list[Member] = []
        for ref in self.members:
            fault_only = ref.startswith("task:") and ref.split(":", 1)[1] in self.fault_only
            if ref in root_set:
                members.append(Member(ref, "R1", None, fault_only=fault_only))
                continue
            seq, _, via_from, rule, p2 = best[ref]
            members.append(
                Member(
                    ref,
                    rule,
                    Via(via_from, seq),
                    fault_only=fault_only,
                    refinement="P2" if p2 else None,
                )
            )
        members.sort(key=_presentation_order)
        events = self.view.events_in_seq_order()
        log_range = LogRange(events[0].seq, events[-1].seq) if events else None
        return DamageSet(roots=self.roots, members=tuple(members), log_range=log_range)


def _presentation_order(member: Member) -> tuple[int, int, ObjRef]:
    if member.via is None:
        return (0, 0, member.ref)
    return (1, member.via.event_seq, member.ref)
