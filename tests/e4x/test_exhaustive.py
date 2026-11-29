"""Tests of the E4-X exhaustive checker (X12b): the generator, the oracle and the ablations."""

import json
from pathlib import Path

import core
import emit
import gen
import oracle
import refclosure
import symmetry
import wellformed

from rippleback.closure import closure
from rippleback.closure.memview import InMemoryLedgerView

ROOT = Path(__file__).resolve().parents[2]
TINY = dict(
    events=3,
    tasks=2,
    keys=2,
    tables=2,
    fields=2,
    docs=1,
    cfgs=2,
    preds=1,
    pred_new=1,
    tool_max=1,
    seeded_q=1,
    msgs=1,
    effs=1,
    many=False,
)


def _bound(**kw: object) -> gen.Bound:
    return gen.Bound(**{"name": "t", **TINY, **kw})  # type: ignore[arg-type]


def test_every_generated_log_is_well_formed() -> None:
    """Every log passes the shape-memoised schema check; every 25th also the full schema check."""
    B = _bound(events=3, tasks=2, keys=1, tables=1, fields=1, tool_max=1)
    n = 0
    for st in gen.walk(gen.St(), B):
        events, vtab = emit.events(st.ops, st.keys, st.tabs, st.seeds)
        mode = "all" if n % 25 == 0 else "shape"
        assert wellformed.check(events, vtab, schema=mode) == [], st.ops
        n += 1
    assert n > 1000


def test_wellformed_rejects_forward_references_and_stale_bases() -> None:
    ev = [
        {
            "seq": 1,
            "ts": "2026-01-01T00:00:01Z",
            "agent_id": "A0",
            "task_id": "T0",
            "kind": "write",
            "epoch": 0,
            "payload": {
                "version": "version:v2",
                "record_key": "K0",
                "table": "B0",
                "op": "update",
                "base_version": "version:v1",
                "value_hash": "1" * 64,
            },
        }
    ]
    seeds = [
        {
            "version_id": "version:v1",
            "record_key": "K0",
            "table": "B0",
            "op": "create",
            "writer_event_seq": None,
        }
    ]
    assert wellformed.check(ev, seeds) == []
    ev[0]["payload"]["base_version"] = "version:v9"
    assert wellformed.check(ev, seeds)
    pred = {
        "seq": 1,
        "ts": "2026-01-01T00:00:01Z",
        "agent_id": "A0",
        "task_id": "T0",
        "kind": "predicate_read",
        "epoch": 0,
        "payload": {
            "predicate_id": "p",
            "table": "B0",
            "predicate": {"expr": "", "fields": []},
            "mutable_fields": [],
            "result_versions": ["version:v7"],
        },
    }
    assert any("forward" in e for e in wellformed.check([pred], seeds))


def test_symmetry_reduction_loses_no_log_and_adds_none() -> None:
    """The reduced enumeration and the unreduced one (any unused id) give the same logs up to
    renaming, and the reduced one never repeats a log."""
    for kw in (
        dict(events=3, tasks=2, keys=1, tables=1, fields=1, docs=1, cfgs=2, msgs=1, many=False),
        dict(
            events=2,
            tasks=3,
            keys=2,
            tables=2,
            fields=2,
            docs=2,
            cfgs=2,
            preds=2,
            tool_max=2,
            seeded_q=2,
            msgs=2,
            effs=2,
            many=True,
        ),
    ):
        B = _bound(**kw)
        reduced: set[str] = set()
        raw: set[str] = set()
        counts = {True: 0, False: 0}
        for canon, out in ((True, reduced), (False, raw)):
            for st in gen.walk(gen.St(), B, canon):
                events, vtab = emit.events(st.ops, st.keys, st.tabs, st.seeds)
                out.add(symmetry.normalize(events, vtab))
                counts[canon] += 1
        assert reduced == raw
        assert counts[True] == len(reduced), "the reduced enumeration repeats a log"
        assert counts[False] > 2 * counts[True]


def test_reference_closure_matches_the_contract_vectors() -> None:
    doc = json.loads((ROOT / "contracts/fixtures/closure/closure_examples.json").read_text("utf-8"))
    for ex in doc["examples"]:
        if any(e.get("epoch", 0) for e in ex["log"]):
            continue  # repair history (X18): the generated logs are all epoch 0
        versions = ex.get("versions", [])
        got = refclosure.ref_closure(ex["roots"], ex["log"], versions)
        assert got == {m["ref"] for m in ex["expected_closure"]}, ex["id"]
        view = InMemoryLedgerView.from_bodies(ex["log"], versions=versions)
        assert got == set(closure(ex["roots"], view).refs), ex["id"]


def test_oracle_pruning_is_lossless() -> None:
    B = _bound(events=3, tasks=2, keys=1, tables=1, fields=1, tool_max=0)
    for i, st in enumerate(gen.walk(gen.St(), B)):
        if i % 7:
            continue
        a = oracle.Oracle(st.ops, st.keys, st.tabs, st.seeds)
        b = oracle.Oracle(st.ops, st.keys, st.tabs, st.seeds, prune=False)
        for root in a.refs:
            ra, rb = a.run(root, omit=True), b.run(root, omit=True)
            assert (ra["U"], ra["Uf"], ra["Uo"]) == (rb["U"], rb["Uf"], rb["Uo"]), (st.ops, root)


def test_the_closure_is_sound_and_minimal_on_a_small_bound() -> None:
    """Soundness and minimality hold on every log of the bound (revision 2.2)."""
    B = _bound(
        events=3, tasks=2, keys=1, tables=1, fields=1, tool_max=0, msgs=1, effs=0, pred_new=0
    )
    S = core.Stats()
    cfg = core.Cfg(schema="shape", ablate=True, omit=True)
    for st in gen.walk(gen.St(), B):
        core.process(st, cfg, S)
    assert S.c["soundness_violation_pairs"] == 0
    assert S.c["engine_verify_disagreements"] == 0
    assert S.c["ref_engine_disagreements"] == 0
    assert not S.bad["malformed"]
    for name in ("no_r4_membership", "no_base_edge", "no_task_roots", "revision_1"):
        assert S.c[f"ablation_{name}_unsound_pairs"] > 0, name
    assert S.c["omission_counterexamples"] > 0
    assert S.c["minimality_violation_pairs"] == 0
    # Revision 2 (rule off) over-taints exactly the superseded-row case F1, never unsound.
    assert S.c["ablation_revision_2_overtaint_pairs"] > 0
    assert S.c["ablation_revision_2_unsound_pairs"] == 0


def _vector_state(
    ops: list[tuple[object, ...]],
    keys: dict[int, object],
    tabs: dict[int, object],
    seeds: list[tuple[str, int]],
) -> gen.St:
    st = gen.St()
    st.ops, st.keys, st.tabs, st.seeds = tuple(ops), keys, tabs, tuple(seeds)  # type: ignore[assignment]
    st.nev = len(ops)
    return st


# The three revision 2.2 vectors as generator logs, keyed by their fixture id.
VECTOR_LOGS = {
    "X19_clean_tombstone_supersedes": (
        [("write", 0, "delete", 0, "v2", "v1"), ("pred", 1, 0, (), ())],
        {0: (0, "d", ("v1", "v2"))},
        {0: ()},
        [("v1", 0)],
    ),
    "X20_tainted_tombstone_still_taints": (
        [("start", 0, 0), ("write", 0, "delete", 0, "v2", "v1"), ("pred", 1, 0, (), ())],
        {0: (0, "d", ("v1", "v2"))},
        {0: ()},
        [("v1", 0)],
    ),
    "X21_other_key_and_later_tombstone": (
        [
            ("write", 0, "delete", 1, "v3", "v2"),
            ("pred", 1, 0, (0,), ()),
            ("write", 0, "delete", 0, "v4", "v1"),
        ],
        {0: (0, "d", ("v1", "v4")), 1: (0, "d", ("v2", "v3"))},
        {0: ((0, "i"),)},
        [("v1", 0), ("v2", 1)],
    ),
}


def test_revision_2_2_vectors_are_the_generated_logs_and_the_oracle_agrees() -> None:
    """X19 to X21 are the logs the generator emits; for every root of each log the engine,
    rb-verify and the reference closure agree with each other, and the oracle finds the closure
    sound with a witness for every member."""
    doc = json.loads((ROOT / "contracts/fixtures/closure/closure_examples.json").read_text("utf-8"))
    by_id = {ex["id"]: ex for ex in doc["examples"]}
    for vid, (ops, keys, tabs, seeds) in VECTOR_LOGS.items():
        st = _vector_state(ops, keys, tabs, seeds)
        events, vtab = emit.events(st.ops, st.keys, st.tabs, st.seeds)
        assert events == by_id[vid]["log"], vid
        assert vtab == by_id[vid].get("versions", []), vid
        S = core.Stats()
        core.process(st, core.Cfg(schema="all", omit=True), S)
        assert S.c["pairs"] >= len(by_id[vid]["roots"]), vid
        for name in (
            "soundness_violation_pairs",
            "minimality_violation_pairs",
            "engine_verify_disagreements",
            "ref_engine_disagreements",
        ):
            assert S.c[name] == 0, (vid, name)
        assert not S.bad["malformed"], vid
