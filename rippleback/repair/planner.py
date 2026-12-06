"""`plan` and `preview`: the damage-led plan of plan section 3.8, a pure function of the view.

For each damage-set member:

- a record version: its record is restored to the latest untainted version before the record's
  first tainted one, or tombstoned when tainted work created it (rule: strategy.md `rippleback`);
- an effect: cancelled while held, refunded or reversed when released and the bank takes it back,
  otherwise an open item with a proposed correction a human must approve;
- a task: cancelled when a tainted spawn made it fault-only, otherwise redone from its first
  tainted input (rule 7);
- anything else (a message, document, configuration or queue item): nothing to undo, so it is
  listed as an informational open item and its consumers are repaired as tasks.

`plan` reads the view and the states it is given and nothing else (strategy.md rule 1).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from rippleback.closure import ClosureView, DamageSet, Member, ObjRef, damage_set_hash

from .model import Incident, RepairPlan, StepPlan, StrategyPlan

STRATEGY = "rippleback"
AUTO_APPROVE_BELOW_MINOR = 100_000
"""Compensations of at least this many minor units wait for a human (plan section 3.8, step 4)."""
BANK_KINDS = frozenset({"bank.payout", "bank.transfer"})
RELEASED = frozenset({"released", "executed"})


@dataclass(frozen=True, slots=True)
class EffectFacts:
    """What the log says about one submitted effect."""

    ref: ObjRef
    task_id: str
    kind: str
    effect_class: str
    amount_minor: int | None
    held_in_log: bool


def effect_facts(view: ClosureView) -> dict[ObjRef, EffectFacts]:
    """Every effect submitted in the view, by reference."""
    released = {
        str(e.payload.get("effect"))
        for e in view.events_in_seq_order()
        if e.kind == "effect_release"
    }
    facts: dict[ObjRef, EffectFacts] = {}
    for event in view.events_in_seq_order():
        if event.kind != "effect_submit" or event.task_id is None:
            continue
        p = event.payload
        amount = p.get("amount_minor")
        ref = str(p["effect"])
        facts[ref] = EffectFacts(
            ref,
            event.task_id,
            str(p["kind"]),
            str(p["class"]),
            amount if isinstance(amount, int) else None,
            bool(p.get("hold_until")) and ref not in released,
        )
    return facts


def _record_steps(damage: DamageSet, view: ClosureView) -> list[StepPlan]:
    by_key: dict[str, list[tuple[int, ObjRef]]] = {}
    for member in damage:
        if not member.ref.startswith("version:"):
            continue
        meta = view.version(member.ref)
        if meta is None:
            continue
        seq = meta.writer_event_seq if meta.writer_event_seq is not None else 0
        by_key.setdefault(meta.record_key, []).append((seq, member.ref))
    steps: list[StepPlan] = []
    for key in sorted(by_key):
        tainted = sorted(by_key[key])
        first_seq, first_ref = tainted[0]
        written = {v.ref: v for v in view.versions_of(key)}
        info = written.get(first_ref)
        earlier = [
            v.ref for v in written.values() if v.write_seq < first_seq and v.ref not in damage
        ]
        source: ObjRef | None = max(earlier, key=lambda r: written[r].write_seq, default=None)
        if source is None and info is not None and info.base_version not in damage:
            source = info.base_version
        names = ",".join(ref for _, ref in tainted)
        if source is not None:
            steps.append(StepPlan("restore", source, f"record={key}; tainted={names}"))
        elif info is not None and info.op == "create":
            steps.append(StepPlan("tombstone", key, f"record={key}; tainted={names}"))
        else:
            reason = f"record={key}; no untainted earlier version in the view; tainted={names}"
            steps.append(StepPlan("open_item", first_ref, reason, needs_approval=True))
    return steps


def _effect_steps(
    damage: DamageSet,
    facts: Mapping[ObjRef, EffectFacts],
    states: Mapping[ObjRef, str],
    approve_below: int,
) -> list[StepPlan]:
    steps: list[StepPlan] = []
    for member in sorted(damage, key=lambda m: m.ref):
        if not member.ref.startswith("effect:"):
            continue
        fact = facts.get(member.ref)
        state = states.get(member.ref) or ("held" if fact is not None and fact.held_in_log else "")
        if fact is None:
            steps.append(StepPlan("open_item", member.ref, "effect not found in the view", True))
        elif state == "held":
            steps.append(StepPlan("cancel_effect", member.ref, f"kind={fact.kind}"))
        elif state in RELEASED and fact.kind in BANK_KINDS:
            amount = fact.amount_minor or 0
            mode = "reversal" if fact.kind == "bank.transfer" else "refund"
            steps.append(
                StepPlan(
                    "compensate_effect",
                    member.ref,
                    f"kind={fact.kind}; mode={mode}",
                    needs_approval=amount >= approve_below,
                    amount_minor=fact.amount_minor,
                )
            )
        else:
            why = f"kind={fact.kind}; released irreversible effect; propose a correction"
            steps.append(
                StepPlan("open_item", member.ref, why, True, amount_minor=fact.amount_minor)
            )
    return steps


NOT_REDONE = "not_redone:"
"""Start of the detail of the `open_item` step that records an implicit task as not redone."""


EXTERNAL_DEPENDENT = "depends_on_external:"
"""Start of the detail of the `open_item` step that records a task as not redone because it read an
external task's tainted output (D00-65)."""
EXTERNAL_DEPENDENT_WHY = "depends on the output of an external task the owner must re-run"

CANNOT_RERUN = "cannot_rerun:"
"""Start of the detail of the `open_item` step that records a task as not redone because the redo
path could not re-run it (D00-73). The text after it is `not redone: <why>`, and it becomes the
note of the task's `not_redone` entry in the receipt."""


def implicit_tasks(view: ClosureView) -> frozenset[ObjRef]:
    """The tasks the gateway opened for an external client (`task_start.mode` implicit)."""
    return frozenset(
        f"task:{e.task_id}"
        for e in view.events_in_seq_order()
        if e.kind == "task_start" and e.task_id is not None and e.payload.get("mode") == "implicit"
    )


def external_dependents(
    damage: DamageSet, view: ClosureView, implicit: frozenset[ObjRef]
) -> frozenset[ObjRef]:
    """The damage-set tasks that read a tainted version written by an implicit task, or by another
    such task (repeated to a fixed point). Their input is restored or tombstoned and is not
    written again, so a redo has nothing to read (D00-65)."""
    members = {m.ref for m in damage}
    writer: dict[str, ObjRef] = {}
    reads: dict[ObjRef, set[str]] = {}
    for e in view.events_in_seq_order():
        if e.task_id is None:
            continue
        ref = f"task:{e.task_id}"
        if e.kind == "write" and "version" in e.payload:
            writer[str(e.payload["version"])] = ref
        elif e.kind == "read":
            seen = e.payload.get("versions")
            if isinstance(seen, tuple):
                reads.setdefault(ref, set()).update(str(v) for v in seen)
    skipped = set(implicit)
    while True:
        gone = {v for v, task in writer.items() if task in skipped and v in members}
        more = {t for t, seen in reads.items() if t in members and t not in skipped and seen & gone}
        if not more:
            return frozenset(skipped - implicit)
        skipped |= more


def _task_steps(
    damage: DamageSet, view: ClosureView, cancel_roots: bool, exempt: frozenset[str]
) -> list[StepPlan]:
    steps: list[StepPlan] = []
    implicit = implicit_tasks(view)
    dependents = external_dependents(damage, view, implicit)
    for member in sorted(damage, key=lambda m: (m.via.event_seq if m.via else 0, m.ref)):
        if not member.ref.startswith("task:"):
            continue
        if member.ref in implicit:
            why = (
                f"{NOT_REDONE} an external application's task: its tainted records and effects "
                "are restored or compensated, the task is not re-run and its owner must re-run it"
            )
            steps.append(StepPlan("open_item", member.ref, why))
            continue
        # A root that rule R5(b) added is a task that observed a redo: it is redone, not the fault.
        if member.fault_only or (
            cancel_roots and member.ref in damage.roots and member.ref not in exempt
        ):
            steps.append(StepPlan("cancel_task", member.ref, "fault-only or rolled-back task"))
            continue
        if member.ref in dependents:
            why = f"{EXTERNAL_DEPENDENT} {EXTERNAL_DEPENDENT_WHY}"
            steps.append(StepPlan("open_item", member.ref, why))
            continue
        steps.append(StepPlan("redo_task", member.ref, "", from_seq=redo_from(member, view)))
    return steps


def redo_from(member: Member, view: ClosureView) -> int:
    """The task's first tainted input: `via.event_seq`, or for a root its first event."""
    if member.via is not None:
        return member.via.event_seq
    info = view.task(member.ref.split(":", 1)[1])
    return info.first_seq if info is not None and info.first_seq is not None else 1


def _other_steps(damage: DamageSet) -> list[StepPlan]:
    kinds = ("message:", "document:", "config:", "queue_item:")
    return [
        StepPlan("open_item", m.ref, "info: derived object, its consumers are repaired")
        for m in sorted(damage, key=lambda m: m.ref)
        if m.ref.startswith(kinds)
    ]


def plan(
    damage: DamageSet,
    view: ClosureView,
    incident: Incident,
    *,
    effect_states: Mapping[ObjRef, str] | None = None,
    approve_below_minor: int = AUTO_APPROVE_BELOW_MINOR,
    cancel_root_tasks: bool = False,
    extension_roots: frozenset[str] = frozenset(),
    strategy: str = STRATEGY,
) -> RepairPlan:
    """The plan for `damage` over `view`, which must be the view of the coming repair epoch."""
    facts = effect_facts(view)
    steps = [
        *_record_steps(damage, view),
        *_effect_steps(damage, facts, effect_states or {}, approve_below_minor),
        *_task_steps(damage, view, cancel_root_tasks, extension_roots),
        *_other_steps(damage),
    ]
    touched = frozenset(step.target for step in steps)
    counts = {"restore": 0, "tombstone": 0, "cancel_effect": 0, "compensate_effect": 0}
    counts |= {"redo_task": 0, "cancel_task": 0, "open_item": 0}
    for step in steps:
        counts[step.kind] = counts.get(step.kind, 0) + 1
    counts["needs_approval"] = sum(1 for step in steps if step.needs_approval)
    counts["damage_set"] = len(damage)
    plan_ = StrategyPlan(strategy, incident.incident_id, tuple(steps), touched, counts)
    return RepairPlan(plan_, damage, damage_set_hash(damage.refs), view.epoch)


def preview(plan_: RepairPlan, *, clean_untouched: int | None = None) -> dict[str, object]:
    """The numbers the console shows before approval (plan section 3.8, step 3): "restore 3
    versions, cancel 1 held payout, refund 1 payment, redo 4 tasks, 1 open item, keep N changes
    untouched"."""
    counts = dict(plan_.strategy_plan.preview)
    out: dict[str, object] = {
        "strategy": plan_.strategy_plan.strategy,
        "incident_id": plan_.strategy_plan.incident_id,
        "damage_set_hash": plan_.damage_set_hash,
        "epoch": plan_.epoch,
        "counts": counts,
        "needs_approval": plan_.needs_approval,
        "steps": [
            {
                "kind": s.kind,
                "target": s.target,
                "detail": s.detail,
                "needs_approval": s.needs_approval,
                "from_seq": s.from_seq,
                "amount_minor": s.amount_minor,
            }
            for s in plan_.steps
        ],
    }
    if clean_untouched is not None:
        out["clean_versions_untouched"] = clean_untouched
    return out
