"""Witness agent functions for Theorem 1(b): for a member o of C(X), functions consistent with L
under which o differs in the counterfactual run.

The construction follows the proof sketch. Every function returns the logged value on the logged
input and a fresh value on any other input (`WitnessPolicy`). That realises every R1, R2, R3 and
R4(a) edge. An R4(b) edge needs one more choice: the live version u of the cause's row at the
query must match the predicate in the counterfactual, since the row is absent from the logged
result. The witness sets u's counterfactual value to match and also realises u's own taint, so
u's writer sees a changed input and may write the new value. Roots take fresh clean values unless
an R4(b) edge needs a root to match.
"""

from __future__ import annotations

from typing import Any

from rippleback.closure import DamageSet

from .model import FRESH, Run, WitnessPolicy, World, difference, simulate


def _k_of(world: World, version: str) -> int:
    """The immutable field the version keeps in every run of the witness."""
    seq = world.write_seq.get(version)
    value = world.initial.get(version) if seq is None else world.real_out[seq]
    if value is not None:
        return int(value[0])
    base = world.events[seq - 1]["payload"]["base_version"] if seq is not None else None
    base_value = world.initial.get(base) if base not in world.write_seq else None
    if base in world.write_seq:
        base_value = world.real_out[world.write_seq[base]]
    return int(base_value[0]) if base_value is not None else 0


def fresh_root(world: World, root: str) -> Any:
    if not root.startswith("version:"):
        return ("clean", root)
    return (_k_of(world, root), FRESH)


def build(world: World, damage: DamageSet, target: str) -> tuple[dict[int, Any], dict[str, Any]]:
    """The targeted write values and root values of the witness for `target`."""
    targeted: dict[int, Any] = {}
    roots: dict[str, Any] = {}
    todo, seen = [target], set()
    while todo:
        ref = todo.pop()
        if ref in seen:
            continue
        seen.add(ref)
        member = damage.member(ref)
        assert member is not None, f"{ref} is reached by the witness but not in C"
        if member.via is None:
            continue
        todo.append(member.via.from_ref)
        seq = member.via.event_seq
        if member.rule != "R4":
            continue
        payload = world.events[seq - 1]["payload"]
        cause = member.via.from_ref
        if cause in payload["result_versions"]:
            continue  # R4(a): any change of the cause changes the result
        pred = world.preds[seq]
        key = world.key_of_version[cause]
        live = world.live_version(key, seq)
        assert live is not None
        if live in payload["result_versions"]:
            todo.append(live)  # the row is in the result: changing its live version suffices
            continue
        # The row is absent from the logged result; make it match in the counterfactual. Its
        # immutable field can change only through the version that created it (rule R4(b) for a
        # tainted create, revision 2); its mutable field through its live version.
        clauses = dict(pred.clauses)
        k_now = _k_of(world, live)
        k_target = clauses.get("k", k_now)
        if k_target != k_now:
            origin = world.origin(key)
            if origin is None or not _settable(world, damage, origin):
                continue  # the row's immutable field is fixed; the witness check reports it
            if origin != live:
                _set(world, origin, (k_target, FRESH), targeted, roots)
                todo.append(origin)
        _set(world, live, (k_target, clauses.get("m", FRESH)), targeted, roots)
        todo.append(live)
    return targeted, roots


def _settable(world: World, damage: DamageSet, version: str) -> bool:
    """Whether the witness may choose the version's counterfactual value: it is a root, or its
    writer is tainted when it writes it (attribution R3 through the task)."""
    if version in world.roots:
        return True
    member = damage.member(version)
    return (
        member is not None
        and member.via is not None
        and member.rule == "R3"
        and member.via.from_ref.startswith("task:")
    )


def _set(
    world: World, version: str, value: Any, targeted: dict[int, Any], roots: dict[str, Any]
) -> None:
    if version in world.roots:
        roots.setdefault(version, value)
    else:
        targeted.setdefault(world.write_seq[version], value)


def witness_run(world: World, damage: DamageSet, real: Run, target: str) -> Run:
    """The counterfactual run under the witness functions for `target`. Task roots have their
    function replaced (rule R5(a)); every other root takes a fresh clean value unless an R4(b)
    edge needs a particular one."""
    targeted, chosen = build(world, damage, target)
    roots = {
        root: chosen.get(root, fresh_root(world, root))
        for root in world.roots
        if not root.startswith("task:")
    }
    return simulate(world, WitnessPolicy(world, targeted), roots, real, world.root_tasks)


def unwitnessed(world: World, damage: DamageSet, real: Run) -> list[str]:
    """Members of C for which the constructed witness does not make them differ.

    A task root is the replaced function itself (rule R5(a)): it differs by the definition of the
    counterfactual, not through its inputs, so it needs no witness. Every other root must still
    take a different value, and every non-root member must differ through the log."""
    return [
        member.ref
        for member in damage.members
        if not (member.rule == "R1" and member.ref.startswith("task:"))
        and member.ref not in difference(real, witness_run(world, damage, real, member.ref))
    ]
