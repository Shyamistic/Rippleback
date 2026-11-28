"""`closure(roots, view)`: the least fixed point of rules R1 to R5(a) (contracts/closure_spec.md,
revision 2).

The function is pure: it reads the view through `ClosureView` and nothing else, and the same roots
over the same view give the same damage set, attributions included. Rule R5(b), the repair-time
extension, is run by repair; it reaches `closure()` only as extra task roots (see `extend`).

It runs in two phases.

1. **Reachability (a monotone fixed point).** A worklist of newly added references. Expanding a
   reference taints the input events that name it (`direct_inputs`), adds the versions written on
   it as a base or restore source (R3(c), product-only), and, for a record version with a site,
   stages rule R4 case b for its table: every later predicate read on the table when the version is
   a create or delete, otherwise every later predicate read that refers to a mutable field. R4 is
   staged per table with a coverage pointer per reader list, so each predicate read is tainted at
   most once however many versions of its table enter C. A tainted input puts its task in C and
   taints the task's later outputs (R2); a tainted output puts its product in C (R3(a)); a tainted
   `spawn` makes the child fault-only (R3(b)); a task root has every output tainted (R5(a)). Each
   reference is expanded once and each event tainted once, so the result is the least fixed point
   whatever order the worklist runs in, in time linear in the view plus the taint incidences.
   (A single `seq`-ordered pass would compute the same set, `theory.tex` Lemma 2; the worklist is
   kept because roots are added during an incident and by R5.)
2. **Attribution (decision D00-13).** Over the rule applications that hold at the fixed point, each
   member keeps the one with the smallest `via_seq`, then rule order R1 < R2 < R3 < R4, then
   `via_from` in ASCII order. Roots are always R1 with no edge.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import deque
from collections.abc import Iterable

from rippleback.closure.damage import RULE_RANK, DamageSet, LogRange, Member, Rule, Via
from rippleback.closure.events import TaskInput, TaskOutput
from rippleback.closure.refs import ObjRef, check_ref
from rippleback.closure.view import ClosureView, VersionSite

_ALL_OUTPUTS = 0
"""`first_taint` of a fault-only or root task: every output (seq >= 1) is after it."""
_MEMBERSHIP_OPS = frozenset({"create", "delete"})


class UnresolvedRootError(ValueError):
    """A version root is neither written in the view nor listed in its version table, so rule
    R4(b) cannot be evaluated for it (closure_spec.md section 2)."""

    code = "E_ROOT_UNRESOLVED"


def closure(roots: Iterable[ObjRef], view: ClosureView) -> DamageSet:
    """Compute C(roots) over `view`.

    Raises `InvalidRefError` for a malformed root and `UnresolvedRootError` for a version root
    the view cannot place.
    """
    root_refs = tuple(sorted({check_ref(root) for root in roots}))
    unresolved = [
        ref for ref in root_refs if ref.startswith("version:") and view.version_site(ref) is None
    ]
    if unresolved:
        raise UnresolvedRootError(f"version roots not in the view or version table: {unresolved}")
    state = _Closure(view, root_refs)
    state.run()
    return state.damage_set()


class ExtensionError(ValueError):
    """A recomputed closure lost members of the previous one, which the monotone rules make
    impossible over the same view: the caller passed a different view."""


def extend(
    previous: DamageSet, added_roots: Iterable[ObjRef], view: ClosureView
) -> tuple[DamageSet, frozenset[ObjRef]]:
    """The entry point for root growth: a root added during an incident, or the task roots rule
    R5(b) names at repair time. Returns C(X union added) and the members it adds (the fence's
    `members_added`). Repair, not this function, decides which tasks observed a footprint change
    (closure_spec.md section 5.1).
    """
    damage = closure((*previous.roots, *added_roots), view)
    lost = previous.refs - damage.refs
    if lost:
        raise ExtensionError(f"extension lost members {sorted(lost)}: not the same view")
    return damage, damage.refs - previous.refs


def _task_ref(task_id: str) -> ObjRef:
    """`task:<task_id>` without re-validating; every `task_id` here came from a parsed event."""
    return "task:" + task_id


class _Closure:
    def __init__(self, view: ClosureView, roots: tuple[ObjRef, ...]) -> None:
        self.view = view
        self.roots = roots
        self.members: set[ObjRef] = set(roots)
        self.worklist: deque[ObjRef] = deque(roots)
        self.tainted_inputs: dict[int, TaskInput] = {}
        self.tainted_outputs: dict[int, TaskOutput] = {}
        self.base_edges: list[tuple[ObjRef, int, ObjRef]] = []
        self.first_taint: dict[str, int] = {}
        self.fault_only: set[str] = set()
        self.cover: dict[tuple[str, bool], int] = {}

    # --- phase 1: reachability ----------------------------------------------------------------

    def run(self) -> None:
        for ref in self.roots:
            if ref.startswith("task:"):
                self._lower_first_taint(ref[5:], _ALL_OUTPUTS)  # R5(a)
        while self.worklist:
            self._expand(self.worklist.popleft())

    def _expand(self, ref: ObjRef) -> None:
        for inp in self.view.direct_inputs(ref):
            self._taint_input(inp)
        for write in self.view.writes_based_on(ref):  # R3(c)
            self.base_edges.append((write.product, write.seq, ref))
            self._add(write.product)
        site = self.view.version_site(ref)
        if site is not None:
            self._stage_r4b(site)

    def _stage_r4b(self, site: VersionSite) -> None:
        membership = site.op in _MEMBERSHIP_OPS
        self._taint_predicate_reads(site, mutable_only=not membership)
        if membership:
            # The mutable-field readers are a subset of all readers: mark them covered too.
            seqs, _ = self.view.predicate_reads(site.table, mutable_only=True)
            key = (site.table, True)
            low = bisect_right(seqs, site.write_seq)
            self.cover[key] = min(self.cover.get(key, len(seqs)), low)

    def _taint_predicate_reads(self, site: VersionSite, *, mutable_only: bool) -> None:
        seqs, reads = self.view.predicate_reads(site.table, mutable_only=mutable_only)
        if not reads:
            return
        key = (site.table, mutable_only)
        low = bisect_right(seqs, site.write_seq)
        high = self.cover.get(key, len(reads))
        for inp in reads[low:high]:
            self._taint_input(inp)
        if low < high:
            self.cover[key] = low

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
        """Outputs of the task after `seq` are tainted. Only those between the new and the
        previous first tainted position still need work."""
        previous = self.first_taint.get(task_id)
        if previous is not None and previous <= seq:
            return
        self.first_taint[task_id] = seq
        for out in self.view.outputs_after(task_id, seq):
            if previous is not None and out.seq > previous:
                break
            if out.seq in self.tainted_outputs:
                continue
            self.tainted_outputs[out.seq] = out
            self._add(out.product)
            if out.kind == "spawn":
                self._mark_fault_only(out.product[5:])

    def _mark_fault_only(self, task_id: str) -> None:
        if task_id not in self.fault_only:
            self.fault_only.add(task_id)
            self._lower_first_taint(task_id, _ALL_OUTPUTS)

    # --- phase 2: attribution -----------------------------------------------------------------

    def damage_set(self) -> DamageSet:
        index = _TaintedVersionIndex(self.view, self.members)
        best: dict[ObjRef, tuple[int, int, ObjRef, bool]] = {}

        def offer(ref: ObjRef, seq: int, rule: Rule, via_from: ObjRef, is_p2: bool) -> None:
            candidate = (seq, RULE_RANK[rule], via_from, is_p2)
            current = best.get(ref)
            if current is None or candidate[:3] < current[:3]:
                best[ref] = candidate

        for seq, inp in self.tainted_inputs.items():
            target = _task_ref(inp.task_id)
            if inp.kind == "predicate_read":
                offer(target, seq, "R4", index.predicate_cause(inp, self.members), False)
            else:
                cause = min(ref for ref in inp.refs if ref in self.members)
                offer(target, seq, "R2", cause, inp.is_queue_claim)
        for seq, out in self.tainted_outputs.items():
            offer(out.product, seq, "R3", _task_ref(out.task_id), False)
        for product, seq, source in self.base_edges:
            offer(product, seq, "R3", source, False)
        return self._build(best)

    def _build(self, best: dict[ObjRef, tuple[int, int, ObjRef, bool]]) -> DamageSet:
        root_set = set(self.roots)
        members: list[Member] = []
        for ref in self.members:
            fault_only = ref.startswith("task:") and ref[5:] in self.fault_only
            if ref in root_set:
                members.append(Member(ref, "R1", None, fault_only=fault_only))
                continue
            seq, rank, via_from, is_p2 = best[ref]
            members.append(
                Member(
                    ref,
                    _RANK_RULE[rank],
                    Via(via_from, seq),
                    fault_only=fault_only,
                    refinement="P2" if is_p2 else None,
                )
            )
        members.sort(key=_presentation_order)
        events = self.view.events_in_seq_order()
        log_range = LogRange(events[0].seq, events[-1].seq) if events else None
        return DamageSet(roots=self.roots, members=tuple(members), log_range=log_range)


class _TaintedVersionIndex:
    """Tainted record versions per table, sorted by write position, with running ASCII minima
    over all of them and over the creates and deletes only, so the R4 cause of a predicate read is
    two binary searches."""

    def __init__(self, view: ClosureView, members: set[ObjRef]) -> None:
        by_table: dict[str, list[tuple[int, ObjRef, bool]]] = {}
        for ref in members:
            if ref.startswith("version:"):
                site = view.version_site(ref)
                if site is not None:
                    entry = (site.write_seq, ref, site.op in _MEMBERSHIP_OPS)
                    by_table.setdefault(site.table, []).append(entry)
        self.seqs: dict[str, list[int]] = {}
        self.min_any: dict[str, list[ObjRef | None]] = {}
        self.min_membership: dict[str, list[ObjRef | None]] = {}
        for table, entries in by_table.items():
            entries.sort()
            self.seqs[table] = [write_seq for write_seq, _, _ in entries]
            any_min: ObjRef | None = None
            mem_min: ObjRef | None = None
            any_list: list[ObjRef | None] = []
            mem_list: list[ObjRef | None] = []
            for _, ref, membership in entries:
                any_min = ref if any_min is None or ref < any_min else any_min
                if membership:
                    mem_min = ref if mem_min is None or ref < mem_min else mem_min
                any_list.append(any_min)
                mem_list.append(mem_min)
            self.min_any[table] = any_list
            self.min_membership[table] = mem_list

    def predicate_cause(self, inp: TaskInput, members: set[ObjRef]) -> ObjRef:
        causes: list[ObjRef] = [ref for ref in inp.refs if ref in members]  # R4 case a
        table = inp.table or ""
        seqs = self.seqs.get(table)
        if seqs is not None:
            count = bisect_left(seqs, inp.seq)  # versions written strictly before the read
            if count:
                limb = self.min_any if inp.phantom else self.min_membership
                candidate = limb[table][count - 1]  # R4 case b
                if candidate is not None:
                    causes.append(candidate)
        return min(causes)


_RANK_RULE: dict[int, Rule] = {rank: rule for rule, rank in RULE_RANK.items()}


def _presentation_order(member: Member) -> tuple[int, int, ObjRef]:
    if member.via is None:
        return (0, 0, member.ref)
    return (1, member.via.event_seq, member.ref)
