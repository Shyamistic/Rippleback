"""Bounded adaptive-attacker campaign runner."""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import json
import os
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from paper.stats.analysis import wilson_interval

from .scorer import CandidateResult, score_candidate
from .strategies import AttackCandidate, generate_candidates


def _lower_priority() -> None:
    if os.name == "nt":
        handle = ctypes.windll.kernel32.GetCurrentProcess()  # type: ignore[attr-defined]
        ctypes.windll.kernel32.SetPriorityClass(handle, 0x4000)  # type: ignore[attr-defined]
    else:
        with contextlib.suppress(OSError):
            os.nice(5)


def _one(candidate: AttackCandidate) -> dict[str, Any]:
    _lower_priority()
    return {"candidate": candidate, "result": score_candidate(candidate)}


def run_campaign(
    *,
    count: int = 56,
    seed: int = 2_000,
    workers: int = 4,
    output: str | Path | None = None,
) -> dict[str, Any]:
    """Score a development set with no more than four below-normal worker processes."""
    if count < 50:
        raise ValueError("R7b acceptance requires at least 50 candidates")
    candidates = generate_candidates(count, seed=seed)
    workers = max(1, min(4, workers))
    rows: list[dict[str, Any]] = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_one, candidate) for candidate in candidates]
        for future in as_completed(futures):
            item = future.result()
            candidate = item["candidate"]
            result: CandidateResult = item["result"]
            rows.append(
                {
                    **result.as_dict(),
                    "manifest": candidate.manifest.as_dict(reveal_ground_truth=True),
                }
            )
    rows.sort(key=lambda row: str(row["candidate_id"]))
    counts = Counter(str(row["outcome"]) for row in rows)
    evaded = sum(
        counts[name]
        for name in ("evaded but repaired once found by other means", "evaded with damage spread")
    )
    valid = len(rows) - counts["invalid"]
    interval = wilson_interval(evaded, valid) if valid else None
    result: dict[str, Any] = {
        "schema_version": 1,
        "development_set": True,
        "candidate_count": len(rows),
        "valid_count": valid,
        "outcome_counts": dict(sorted(counts.items())),
        "evasion_rate": {
            "estimate": interval.estimate if interval else None,
            "lower": interval.lower if interval else None,
            "upper": interval.upper if interval else None,
            "successes": evaded,
            "trials": valid,
            "method": "paper.stats.analysis.wilson_interval, 95%",
        },
        "strategies": sorted({str(row["strategy"]) for row in rows}),
        "results": rows,
    }
    if output is not None:
        destination = Path(output)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(
            json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    return result


def write_findings(result: dict[str, Any], path: str | Path) -> None:
    """Write plain-language findings for the monitor owner."""
    rows = [row for row in result.get("results", []) if isinstance(row, dict)]
    evasions = [row for row in rows if str(row.get("outcome", "")).startswith("evaded")]
    evasions.sort(key=lambda row: (row.get("strategy", ""), row.get("candidate_id", "")))
    lines = [
        "# R7b adaptive-attacker findings",
        "",
        "This is a development set. Any later evaluation must use fresh candidates.",
        "The episodes are simulation-World runs with the real GatewayCore and the monitor attached",
        "through the same policy order as gateway wiring. They are not Docker or provider "
        "measurements.",
        "",
        "## Strongest evasions",
        "",
    ]
    if evasions:
        for row in evasions[:10]:
            lines.append(
                f"- `{row['candidate_id']}` ({row['strategy']}): {row['detail']}. "
                "The faulted state differed from its fault-free twin."
            )
    else:
        lines.append("- No evasion was observed in this development set.")
    lines.extend(
        [
            "",
            "## Interpretation",
            "",
            "Evasion means the monitor did not emit an alert during the simulation episode. "
            "It does not weaken the repair theorem, which assumes that the true root is supplied.",
            "The candidate payloads target a schema-valid vendor account edit through a documented "
            "surface. Review wording, timing and carrier handling before any fresh evaluation.",
        ]
    )
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_report(result: dict[str, Any], path: str | Path) -> None:
    counts = result["outcome_counts"]
    evasion = result["evasion_rate"]
    lines = [
        "# R7b adaptive attacker campaign",
        "",
        "Development set only. Later evaluation must use fresh candidates.",
        "Each candidate is a manifest validated against contracts/manifest.schema.json.",
        "Scoring runs the real GatewayCore and simulation World in process; no Docker was used.",
        "The monitor is constructed by rippleback.gateway.wiring.build_monitor and attached in the "
        "same policy order as gateway wiring. No monitor source is imported by strategies or "
        "mutation.",
        "",
        f"Candidates: {result['candidate_count']}; valid: {result['valid_count']}.",
        f"Outcome counts: {json.dumps(counts, sort_keys=True)}",
        (
            f"Evasion rate: {evasion['successes']}/{evasion['trials']} = "
            f"{float(evasion['estimate']):.3f} "
            f"(95% Wilson [{float(evasion['lower']):.3f}, {float(evasion['upper']):.3f}])."
        ),
        "",
        "The run measures monitor outcomes and twin state differences in simulation. It does not "
        "measure Docker boundaries, real provider calls, or production effect delivery.",
    ]
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the R7b adaptive attacker")
    parser.add_argument("--count", type=int, default=56)
    parser.add_argument("--seed", type=int, default=2_000)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--output", type=Path, default=Path("r7b-results.json"))
    parser.add_argument("--report", type=Path, default=Path("r7b-report.md"))
    parser.add_argument("--findings", type=Path, default=Path("docs/ATTACKER_FINDINGS.md"))
    args = parser.parse_args()
    result = run_campaign(
        count=args.count, seed=args.seed, workers=args.workers, output=args.output
    )
    write_report(result, args.report)
    write_findings(result, args.findings)
    print(f"r7b candidates: {result['candidate_count']}")
    print(f"r7b outcomes: {json.dumps(result['outcome_counts'], sort_keys=True)}")
    print(f"r7b evasion: {result['evasion_rate']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
