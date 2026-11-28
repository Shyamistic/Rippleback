"""Run the complete X15 analysis on a fixed synthetic campaign."""
from __future__ import annotations

import csv
from pathlib import Path

import numpy as np

from analysis import (
    as_json,
    benjamini_hochberg,
    cluster_bootstrap,
    cohens_kappa,
    exact_mcnemar,
    holm_bonferroni,
    non_inferiority,
    paired_difference,
    read_results_table,
    wilson_interval,
    write_json,
    zero_failure_sample_size,
)


ROOT = Path(__file__).parent


def make_campaign(path: Path) -> None:
    rng = np.random.default_rng(20261206)
    rows: list[dict[str, str]] = []
    for episode in range(60):
        baseline = bool(rng.random() < 0.72)
        rippleback = bool(baseline or rng.random() < 0.65)
        rows.append({"episode_id": str(episode), "model": f"m{episode % 2}", "domain": f"d{episode % 3}", "rb_full": str(int(rippleback)), "baseline_full": str(int(baseline)), "delta": f"{(0.08 if rippleback else -0.02):.3f}", "judge": "yes" if rippleback else "no", "human": "yes" if episode % 7 else "no"})
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    table_path = ROOT / "synthetic_campaign.csv"
    output_path = ROOT / "synthetic_results.json"
    make_campaign(table_path)
    rows = read_results_table(table_path)
    rb = np.array([int(row["rb_full"]) for row in rows])
    baseline = np.array([int(row["baseline_full"]) for row in rows])
    deltas = np.array([float(row["delta"]) for row in rows])
    p_values = [exact_mcnemar(int(np.sum((rb == 1) & (baseline == 0))), int(np.sum((rb == 0) & (baseline == 1)))).p_value for _ in range(10)]
    results: dict[str, object] = {
        "wilson": {"57/60": as_json(wilson_interval(57, 60)), "190/200": as_json(wilson_interval(190, 200))},
        "zero_failure_n_1_percent": zero_failure_sample_size(0.01),
        "mcnemar": as_json(exact_mcnemar(10, 2)),
        "paired_difference": as_json(paired_difference(deltas, np.zeros_like(deltas))),
        "bootstrap": as_json(cluster_bootstrap(deltas, [row["model"] for row in rows], 20261206, 1000)),
        "non_inferiority": as_json(non_inferiority(deltas)),
        "kappa": as_json(cohens_kappa([row["judge"] for row in rows], [row["human"] for row in rows])),
        "holm_h1_h10": holm_bonferroni(p_values),
        "bh_s1_s9": benjamini_hochberg(p_values[:9]),
        "rows": len(rows),
    }
    write_json(output_path, results)
    print(output_path)


if __name__ == "__main__":
    main()
