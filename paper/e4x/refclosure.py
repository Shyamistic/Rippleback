"""A third, flag-driven implementation of the closure rules, for the ablations (X12b, V03).

With every flag on it is revision 2.2 and must equal both the engine and rb-verify (the checker
asserts this on every log). With a flag off it is the closure without that rule, so the checker
can show that the oracle finds a counterexample for it by itself.

Flags (each names the rule it removes):
  r4_membership   R4(b) fires for a tainted create or delete whatever the predicate fields (D00-34)
  base_edge       R3(c) the product-only base-version edge (D00-37)
  task_roots      R5(a) a task root taints its outputs (D00-35)
  spawn_fault_only  a child is fault-only when a tainted *spawn* made it (D00-36); off means the
                  revision-1 prose: also when the spawning event's ``from_message`` is tainted
  r4_clean_delete revision 2.2 (D00-58, finding F1): a version of a row is not a phantom witness
                  for a predicate read when an epoch-0 tombstone of the same key, written by an
                  untainted task and itself not a root, lies between the version (or is the
                  version) and the read. The tombstone happens in both runs, so the row is gone
                  in both and the query cannot see the difference. It is monotone in C: a
                  tombstone that later becomes tainted stops discounting, which only adds
                  members. Off, it is revision 2, and the checker counts the pairs it over-taints.
"""

from __future__ import annotations

from typing import Any

FLAGS_ON = {
    "r4_membership": True,
    "base_edge": True,
    "task_roots": True,
    "spawn_fault_only": True,
    "r4_clean_delete": True,
}
ABLATIONS = {
    "revision_2": {"r4_clean_delete": False},
    "no_r4_membership": {"r4_membership": False},
    "no_base_edge": {"base_edge": False},
    "no_task_roots": {"task_roots": False},
    "from_message_fault_only": {"spawn_fault_only": False},
    "revision_1": {
        "r4_membership": False,
        "base_edge": False,
        "task_roots": False,
        "spawn_fault_only": False,
    },
}
_IN = {"task_start", "read", "predicate_read", "msg_deliver", "tool_result"}
_OUT = {"write", "msg_send", "effect_submit", "spawn"}
_PRODUCT = {"write": "version", "msg_send": "message", "effect_submit": "effect", "spawn": "child_task"}


def ref_closure(
    roots: list[str], events: list[dict[str, Any]], versions: list[dict[str, Any]], **flags: bool
) -> set[str]:
    f = {**FLAGS_ON, **flags}
    where: dict[str, tuple[str, str, int]] = {
        v["version_id"]: (v["table"], v["op"], 0) for v in versions
    }
    for e in events:
        if e["kind"] == "write":
            p = e["payload"]
            where[p["version"]] = (p["table"], p["op"], e["seq"])
    members = set(roots)
    deletes: dict[str, list[tuple[int, str]]] = {}
    key_of: dict[str, str] = {}
    for e in events:
        if e["kind"] == "write":
            key_of[e["payload"]["version"]] = e["payload"]["record_key"]
            if e["payload"]["op"] == "delete" and e.get("epoch", 0) == 0:
                deletes.setdefault(e["payload"]["record_key"], []).append((e["seq"], e["payload"]["version"]))
    for v in versions:
        key_of[v["version_id"]] = v["record_key"]
    root_set = set(roots)
    task_root = {r[5:] for r in roots if r.startswith("task:")} if f["task_roots"] else set()
    fault_only: set[str] = set()
    tin: set[int] = set()
    tout: set[int] = set()
    first_in: dict[str, int] = {}
    changed = True
    while changed:
        changed = False
        for e in events:
            seq, kind, tid, p = e["seq"], e["kind"], e["task_id"], e["payload"]
            if kind in _IN and seq not in tin and _tainted(
                e, p, members, where, f, task_root, (tout, deletes, key_of, root_set)
            ):
                tin.add(seq)
                first_in[tid] = min(first_in.get(tid, seq), seq)
                changed |= _add(members, "task:" + tid)
            if kind in _OUT and seq not in tout:
                if (
                    tid in task_root
                    or tid in fault_only
                    or (tid in first_in and first_in[tid] < seq)
                ):
                    tout.add(seq)
                    changed |= _add(members, p[_PRODUCT[kind]])
                    if kind == "spawn":
                        child = p["child_task"][5:]
                        if child not in fault_only:
                            fault_only.add(child)
                            changed = True
            if kind == "spawn" and not f["spawn_fault_only"]:
                child = p["child_task"][5:]
                if p["from_message"] in members and child not in fault_only:
                    fault_only.add(child)
                    changed = True
            if kind == "write" and f["base_edge"] and p["base_version"] in members:
                changed |= _add(members, p["version"])
    return members


def _add(members: set[str], ref: str) -> bool:
    if ref in members:
        return False
    members.add(ref)
    return True


def _tainted(
    e: dict[str, Any],
    p: dict[str, Any],
    members: set[str],
    where: dict[str, tuple[str, str, int]],
    f: dict[str, bool],
    task_root: set[str],
    clean: tuple[Any, ...] = (),
) -> bool:
    kind = e["kind"]
    if kind == "task_start":
        return f"config:{p['config_version']}" in members or e["task_id"] in task_root
    if kind == "read":
        if p["primitive"] == "queue_claim":
            return p["claimed"] in members
        return any(v in members for v in p["versions"]) or any(
            d in members for d in p.get("documents", [])
        )
    if kind == "msg_deliver":
        return p["message"] in members
    if kind == "tool_result":
        return any(r in members for r in p["derived_from"])
    if any(v in members for v in p["result_versions"]):
        return True
    phantom = bool(set(p["predicate"]["fields"]) & set(p["mutable_fields"]))
    for ref in members:
        w = where.get(ref)
        if w and w[0] == p["table"] and w[2] < e["seq"]:
            if phantom or (f["r4_membership"] and w[1] in ("create", "delete")):
                if f["r4_clean_delete"] and _superseded(ref, w[2], e["seq"], clean):
                    continue
                return True
    return False


def _superseded(ref: str, written: int, read: int, clean: tuple[Any, ...]) -> bool:
    """A clean tombstone of the version's key at or after it and before the read."""
    tout, deletes, key_of, roots = clean
    for seq, tomb in deletes.get(key_of.get(ref, ""), ()):
        if written <= seq < read and seq not in tout and tomb not in roots:
            return True
    return False
