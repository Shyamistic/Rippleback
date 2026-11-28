"""Turn merged unit statistics into the E4-X result record (X12b)."""

from __future__ import annotations

import dataclasses
import datetime
from typing import Any

import gen

SYMMETRY = {
    "renamed_by_first_appearance": [
        "task ids", "record (key) ids", "table ids", "predicate field ids", "document ids",
        "configuration ids",
    ],
    "already_canonical_by_counter": [
        "version ids", "message ids", "effect ids", "queue item ids",
    ],
    "not_reduced": [
        "the order of events (every interleaving is a different log)",
        "which task acts at each step",
        "which message a claim takes (queue order is fixed by FIFO, not chosen)",
    ],
    "checked_by": "tests/e4x/test_symmetry.py compares the reduced enumeration with the unreduced "
    "one (every unused id allowed) after renaming, on small bounds",
}


def depth_for(B: gen.Bound) -> int:
    return 2 if B.events <= 3 else 3


def _kinds(c: dict[str, int], prefix: str) -> dict[str, int]:
    return {k[len(prefix):]: v for k, v in sorted(c.items()) if k.startswith(prefix)}


def summarise(B: gen.Bound, res: dict[str, Any], wall_this_call: float) -> dict[str, Any]:
    st = res["stats"]
    c: dict[str, int] = st["c"]
    ex = {k: v[1] for k, v in st["ex"].items()}
    abl: dict[str, Any] = {}
    for name in ("no_r4_membership", "no_base_edge", "no_task_roots", "from_message_fault_only", "revision_1"):
        abl[name] = {
            "unsound_log_root_pairs": c.get(f"ablation_{name}_unsound_pairs", 0),
            "over_tainted_log_root_pairs": c.get(f"ablation_{name}_overtaint_pairs", 0),
            "smallest_unsound": ex.get(f"ablation_{name}_unsound"),
            "smallest_over_tainted": ex.get(f"ablation_{name}_overtaint"),
        }
    return {
        "bound": dataclasses.asdict(B),
        "logs": c.get("logs", 0),
        "logs_by_event_count": {int(k): v for k, v in _kinds(c, "logs_events_").items()},
        "logs_containing_event_kind": _kinds(c, "logs_with_"),
        "events_by_kind": _kinds(c, "events_"),
        "log_root_pairs": c.get("pairs", 0),
        "roots_by_object_kind": _kinds(c, "roots_"),
        "behaviours_checked": c.get("behaviours", 0),
        "real_runs_consistent_with_logs": c.get("real_worlds", 0),
        "closure_members_checked": c.get("members", 0),
        "members_with_a_witness_in_the_commission_class": c.get("members_witnessed", 0),
        "members_witnessed_only_by_a_footprint_change": c.get("members_need_footprint_change", 0),
        "members_whose_witness_needs_a_missing_output": c.get("members_need_existence_change", 0),
        "behaviours_with_footprint_change_outside_class": c.get("behaviours_footprint_change", 0),
        "soundness_violation_pairs": c.get("soundness_violation_pairs", 0),
        "minimality_violation_pairs": c.get("minimality_violation_pairs", 0),
        "minimality_violation_members": c.get("minimality_violation_members", 0),
        "minimality_violations_explained_by_f1": c.get("minimality_violation_pairs_explained_by_f1", 0),
        "candidate_refinement": {
            "pairs": c.get("candidate_pairs", 0),
            "exact_pairs": c.get("candidate_exact_pairs", 0),
            "unsound_pairs": c.get("candidate_unsound_pairs", 0),
            "unwitnessed_pairs": c.get("candidate_unwitnessed_pairs", 0),
            "pairs_where_it_differs_from_revision_2": c.get("candidate_differs_from_engine_pairs", 0),
            "smallest_inexact": ex.get("candidate_inexact"),
        },
        "smallest_soundness_violation": ex.get("soundness_violation"),
        "smallest_minimality_violation": ex.get("minimality_violation"),
        "well_formed_logs_checked": c.get("wellformed_checked", 0),
        "malformed_logs": len(st["bad"]["malformed"]),
        "engine_verify_agreeing_pairs": c.get("engine_verify_agree", 0),
        "engine_verify_disagreements": c.get("engine_verify_disagreements", 0),
        "reference_closure_disagreements": c.get("ref_engine_disagreements", 0),
        "disagreement_examples": st["bad"]["disagreements"][:5],
        "revision_1_ablations": abl,
        "omission": {
            "behaviours_with_a_created_omitted_key": c.get("behaviours_omission", 0),
            "log_root_pairs_unsound_under_omission": c.get("omission_counterexamples", 0),
            "smallest": ex.get("omission"),
        },
        "task_root_does_not_run": {
            "task_root_pairs": c.get("task_root_pairs_strict", 0),
            "pairs_with_unwitnessed_members": c.get("task_root_pairs_with_unwitnessed_strict", 0),
            "members_unwitnessed": c.get("members_unwitnessed_if_task_root_does_not_run", 0),
            "smallest": ex.get("strict_task_root_unwitnessed"),
        },
        "a10_necessity_pairs": c.get("a10_necessity_pairs", 0),
        "units": res["units"],
        "cpu_seconds": round(res["cpu_seconds"], 1),
        "wall_seconds": round(res["wall_seconds"] or wall_this_call, 1),
        "sessions": res["sessions"],
        "symmetry_reduction": SYMMETRY,
    }


def brief(s: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "logs", "log_root_pairs", "behaviours_checked", "closure_members_checked",
        "soundness_violation_pairs", "minimality_violation_pairs",
        "minimality_violations_explained_by_f1", "malformed_logs",
        "engine_verify_disagreements", "reference_closure_disagreements", "cpu_seconds", "wall_seconds",
    )
    return {"bound": s["bound"]["name"], **{k: s[k] for k in keys}}


def exit_code(s: dict[str, Any], strict: bool) -> int:
    """Soundness violations, malformed logs and disagreements always fail. A minimality violation
    fails unless it is the registered finding F1 (the candidate refinement is exact on its pair);
    ``strict`` fails on F1 too."""
    bad = (
        s["soundness_violation_pairs"]
        or s["malformed_logs"]
        or s["engine_verify_disagreements"]
        or s["reference_closure_disagreements"]
        or s["minimality_violation_pairs"] - s["minimality_violations_explained_by_f1"]
    )
    if bad or (strict and s["minimality_violation_pairs"]):
        return 1
    return 0


def assemble(results: list[dict[str, Any]], machine: dict[str, Any], commit: str, wall: float) -> dict[str, Any]:
    top = max(results, key=lambda r: (r["bound"]["events"], r["logs"]))
    return {
        "experiment": "E4-X",
        "revision": "2",
        "work_item": "X12b",
        "generated_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "commit_of_checker": commit,
        "machine": machine,
        "largest_bound": top["bound"]["name"],
        "headline": {k: top[k] for k in (
            "logs", "log_root_pairs", "behaviours_checked", "closure_members_checked",
            "soundness_violation_pairs", "minimality_violation_pairs",
            "engine_verify_disagreements", "wall_seconds", "cpu_seconds")},
        "bounds": results,
        "total_wall_seconds": round(wall, 1),
        "violations": [r["smallest_soundness_violation"] for r in results if r["smallest_soundness_violation"]],
        "engine_verify_disagreements": [d for r in results for d in r["disagreement_examples"]],
        "deterministic": True,
    }
