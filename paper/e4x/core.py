"""Check one generated log against the engine, rb-verify, the oracle and the ablations (X12b)."""

from __future__ import annotations

import json
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for p in (str(HERE), str(ROOT), str(ROOT / "verify")):
    if p not in sys.path:
        sys.path.insert(0, p)

import emit  # noqa: E402
import oracle  # noqa: E402
import refclosure  # noqa: E402
import wellformed  # noqa: E402
import worlds  # noqa: E402
from rippleback.closure import closure  # noqa: E402
from rippleback.closure.memview import InMemoryLedgerView  # noqa: E402
from verify.rb_verify.closure import closure as verify_closure  # noqa: E402


@dataclass(frozen=True)
class Cfg:
    wellformed: bool = True
    schema: str = "shape"
    ablate: bool = True
    omit: bool = False
    strict_task_roots: bool = False


class Stats:
    """Additive counters plus, per name, the smallest example seen."""

    def __init__(self) -> None:
        self.c: Counter[str] = Counter()
        self.ex: dict[str, tuple[Any, ...]] = {}
        self.bad: dict[str, list[Any]] = {"violations": [], "disagreements": [], "malformed": []}

    def example(self, name: str, key: tuple[Any, ...], payload: dict[str, Any]) -> None:
        if name not in self.ex or key < self.ex[name][0]:
            self.ex[name] = (key, payload)

    def merge(self, other: dict[str, Any]) -> None:
        self.c.update(other["c"])
        for name, (key, payload) in other["ex"].items():
            self.example(name, tuple(key), payload)
        for name, items in other["bad"].items():
            if len(self.bad[name]) < 20:
                self.bad[name] += items[: 20 - len(self.bad[name])]

    def dump(self) -> dict[str, Any]:
        return {"c": dict(self.c), "ex": {k: [list(v[0]), v[1]] for k, v in self.ex.items()}, "bad": self.bad}


def _attrs(damage: Any) -> dict[str, tuple[Any, ...]]:
    return {
        m.ref: (
            m.rule,
            None if m.via is None else m.via.from_ref,
            None if m.via is None else m.via.event_seq,
            m.fault_only,
            m.refinement,
        )
        for m in damage
    }


def _verify_attrs(result: Any) -> dict[str, tuple[Any, ...]]:
    return {
        r: (a.rule, a.via_from, a.via_seq, a.fault_only, a.refinement) for r, a in result.members.items()
    }


def _mask(refs: Any, bit: dict[str, int]) -> int:
    m = 0
    for r in refs:
        m |= bit[r]
    return m


def _names(mask: int, refs: list[str]) -> list[str]:
    return [r for i, r in enumerate(refs) if mask >> i & 1]


def _root_variants(st: Any, root: str) -> list[tuple[int, int | None] | None]:
    """A seeded version whose key no event placed in a table has an unknown table. The version
    table states it, and R4(b) reads it, so each table of the log (and a table the log never
    names) is a different log + version table. Everything else has one variant."""
    if root.startswith("version:"):
        kid = next((k for v, k in st.seeds if v == root[8:]), None)
        if kid is not None and st.keys[kid][0] is None:
            tabs = sorted({v[0] for v in st.keys.values() if v[0] is not None} | set(st.tabs))
            return [None, *((kid, t) for t in tabs)]
    return [None]


def process(st: Any, cfg: Cfg, S: Stats) -> None:
    events, vtab = emit.events(st.ops, st.keys, st.tabs, st.seeds)
    refs = emit.objects(st.ops, st.seeds)
    bit = {r: 1 << i for i, r in enumerate(refs)}
    S.c["logs"] += 1
    S.c[f"logs_events_{len(events)}"] += 1
    for kind in {e["kind"] for e in events}:
        S.c[f"logs_with_{kind}"] += 1
    for e in events:
        S.c[f"events_{e['kind']}"] += 1
    if cfg.wellformed:
        errs = wellformed.check(events, vtab, cfg.schema)
        S.c["wellformed_checked"] += 1
        if errs:
            S.bad["malformed"].append({"ops": json.dumps(st.ops), "errors": errs[:5]})
    view = InMemoryLedgerView.from_bodies(events, versions=vtab)
    oracles: dict[Any, oracle.Oracle] = {}
    for root in refs:
        S.c[f"roots_{root.split(':')[0]}"] += 0
        for variant in _root_variants(st, root):
            patch = None if variant is None else {variant[0]: variant[1]}
            ev, vt, vw = events, vtab, view
            if patch:
                keys2 = {k: ((patch.get(k, v[0])), *v[1:]) for k, v in st.keys.items()}
                if worlds.first_world(st.ops, keys2, st.tabs, st.seeds) is None:
                    S.c["root_variants_unrealizable"] += 1
                    continue
                ev, vt = emit.events(st.ops, st.keys, st.tabs, st.seeds, patch)
                vw = InMemoryLedgerView.from_bodies(ev, versions=vt)
            _pair(st, cfg, S, root, patch, ev, vt, vw, refs, bit, oracles)


def _pair(
    st: Any,
    cfg: Cfg,
    S: Stats,
    root: str,
    patch: dict[int, int | None] | None,
    events: list[dict[str, Any]],
    vtab: list[dict[str, Any]],
    view: Any,
    refs: list[str],
    bit: dict[str, int],
    oracles: dict[Any, oracle.Oracle],
) -> None:
    S.c["pairs"] += 1
    S.c[f"roots_{root.split(':')[0]}"] += 1
    try:
        damage = closure([root], view)
        eng_attrs = _attrs(damage)
        ver_attrs = _verify_attrs(verify_closure([root], events, vtab))
    except Exception as exc:  # an engine or verifier error is a finding, never skipped
        S.bad["disagreements"].append({"root": root, "ops": json.dumps(st.ops), "error": repr(exc)})
        return
    if eng_attrs != ver_attrs:
        S.c["engine_verify_disagreements"] += 1
        S.bad["disagreements"].append(
            {"root": root, "ops": json.dumps(st.ops), "engine": eng_attrs, "verify": ver_attrs}
        )
    S.c["engine_verify_agree"] += eng_attrs == ver_attrs
    ref_set = refclosure.ref_closure([root], events, vtab)
    if ref_set != set(eng_attrs):
        S.c["ref_engine_disagreements"] += 1
        S.bad["disagreements"].append({"root": root, "ops": json.dumps(st.ops), "ref": sorted(ref_set), "engine": sorted(eng_attrs)})
    cmask = _mask(eng_attrs, bit)
    S.c["members"] += cmask.bit_count()
    key = tuple(sorted(patch.items())) if patch else ()
    orc = oracles.get(key)
    if orc is None:
        orc = oracles[key] = oracle.Oracle(st.ops, st.keys, st.tabs, st.seeds, patch)
    res = orc.run(root, cmask, omit=cfg.omit, trace=True)
    S.c["behaviours"] += res["leaves"]
    S.c["real_worlds"] += res["worlds"]
    U, Uf = res["U"], res["Uf"]
    unsound = U & ~cmask
    unwitnessed = cmask & ~(U | Uf)
    S.c["members_witnessed"] += (cmask & U).bit_count()
    S.c["members_need_footprint_change"] += (cmask & ~U & Uf).bit_count()
    S.c["members_need_existence_change"] += (cmask & U & ~res["Uv"]).bit_count()
    S.c["behaviours_footprint_change"] += res["leaves_f"]
    if Uf & ~cmask:
        S.c["a10_necessity_pairs"] += 1  # unsound outside the footprint class A10 defines
    if unsound or unwitnessed:
        if unsound:
            S.c["soundness_violation_pairs"] += 1
            S.example("soundness_violation", (len(events), len(refs), json.dumps(st.ops)), _example(events, vtab, root, _names(unsound, refs), []))
        if unwitnessed:
            S.c["minimality_violation_pairs"] += 1
            S.c["minimality_violation_members"] += unwitnessed.bit_count()
            S.example("minimality_violation", (len(events), len(refs), json.dumps(st.ops)), _example(events, vtab, root, [], _names(unwitnessed, refs)))
        S.bad["violations"].append(
            {
                "root": root,
                "events": events,
                "versions": vtab,
                "not_in_closure": _names(unsound, refs),
                "no_witness": _names(unwitnessed, refs),
                "witness": res["witness"],
            }
        )
    n = len(events)
    if cfg.strict_task_roots and root.startswith("task:"):
        # theory.tex defines a task root's clean value as "does not run"; that is one behaviour
        # of the class above, so it can only witness fewer members.
        rs = orc.run(root, cmask, strict=True)
        lost = cmask & ~(rs["U"] | rs["Uf"])
        S.c["task_root_pairs_strict"] += 1
        S.c["members_unwitnessed_if_task_root_does_not_run"] += lost.bit_count()
        if rs["U"] & ~cmask:
            S.c["strict_task_root_unsound"] += 1
        if lost:
            S.c["task_root_pairs_with_unwitnessed_strict"] += 1
            S.example("strict_task_root_unwitnessed", (n, len(refs), json.dumps(st.ops)), _example(events, vtab, root, [], _names(lost, refs)))
    if cfg.omit:
        S.c["behaviours_omission"] += res["leaves_o"]
        extra = res["Uo"] & ~cmask
        if extra:
            S.c["omission_counterexamples"] += 1
            S.example("omission", (n, len(refs), json.dumps(st.ops)), _example(events, vtab, root, _names(extra, refs), []))
    if cfg.ablate:
        cand = _mask(refclosure.ref_closure([root], events, vtab, r4_clean_delete=True), bit)
        S.c["candidate_pairs"] += 1
        c_unsound, c_unwit = U & ~cand, cand & ~(U | Uf)
        S.c["candidate_unsound_pairs"] += bool(c_unsound)
        S.c["candidate_unwitnessed_pairs"] += bool(c_unwit)
        S.c["candidate_exact_pairs"] += not (c_unsound or c_unwit)
        S.c["candidate_differs_from_engine_pairs"] += cand != cmask
        if unwitnessed:
            S.c["minimality_violation_pairs_explained_by_f1"] += not (c_unsound or c_unwit)
        if c_unsound or c_unwit:
            S.example("candidate_inexact", (n, len(refs), json.dumps(st.ops)), _example(events, vtab, root, _names(c_unsound, refs), _names(c_unwit, refs)))
        for name, flags in refclosure.ABLATIONS.items():
            c = _mask(refclosure.ref_closure([root], events, vtab, **flags), bit)
            miss, over = U & ~c, c & ~U
            if miss:
                S.c[f"ablation_{name}_unsound_pairs"] += 1
                S.example(f"ablation_{name}_unsound", (n, len(refs), json.dumps(st.ops)), _example(events, vtab, root, _names(miss, refs), []))
            if over:
                S.c[f"ablation_{name}_overtaint_pairs"] += 1
                S.example(f"ablation_{name}_overtaint", (n, len(refs), json.dumps(st.ops)), _example(events, vtab, root, [], _names(over, refs)))


def _example(events: list[dict[str, Any]], vtab: list[dict[str, Any]], root: str, missing: list[str], extra: list[str]) -> dict[str, Any]:
    return {"root": root, "events": events, "versions": vtab, "missing_from_closure": missing, "extra_in_closure": extra}
