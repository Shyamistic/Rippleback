"""Campaign 1 for every strategy: W17's 1,600 simulation runs, each repaired by Rippleback, B1 to
B7 and the negative control on its own fresh `World`, and scored against the fault-free twin.

    python -m baselines.campaign run --output results.json --workers 4
    python -m baselines.campaign report --input results.json --markdown docs/BASELINES.md

This is a simulation: the true root is given to every strategy, the agents are scripts, nothing is
detected, and the families share three incident shapes (`baselines.scenarios`). Intervals are the
cluster bootstrap of `paper/stats/analysis.py`, resampling whole (family, seed) clusters.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import ctypes
import gzip
import json
import logging
import os
import time
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from rippleback.repair.executor import repair
from rippleback.repair.sim import World

from .scenarios import FAMILY_SHAPE, Snapshot, Spec, build, measure, snapshot, spec_for
from .world import run_baseline

STRATEGIES = ("rippleback", "B1", "B2", "B3", "B4", "B5", "B6", "B7", "NC")
METRICS = (
    "repair_recall",
    "healthy_retention",
    "wrong_records_left",
    "tasks_redone",
    "effects_compensated",
    "wrong_effects_left",
)
FIRST_SEED = 20261127  # harness.campaign: seed = FIRST_SEED + seed_index + episode * 1000
_TWINS: dict[tuple[int, bool], Snapshot] = {}


def _lower_priority() -> None:
    if os.name == "nt":
        handle = ctypes.windll.kernel32.GetCurrentProcess()  # type: ignore[attr-defined,unused-ignore]
        ctypes.windll.kernel32.SetPriorityClass(handle, 0x4000)  # type: ignore[attr-defined,unused-ignore]
    else:
        with contextlib.suppress(OSError):
            os.nice(5)  # type: ignore[attr-defined,unused-ignore]


async def _twin(spec: Spec) -> Snapshot:
    """The fault-free run of the same workload; it depends only on size and release."""
    key = (spec.invoices, spec.released)
    if key not in _TWINS:
        async with World.open() as world:
            await build(world, spec, faulted=False)
            _TWINS[key] = snapshot(world)
    return _TWINS[key]


async def run_strategy(spec: Spec, name: str) -> dict[str, Any]:
    """One strategy on one fresh faulted world; the metrics against the twin."""
    twin = await _twin(spec)
    error: str | None = None
    started = time.perf_counter()
    async with World.open() as world:
        built = await build(world, spec, faulted=True)
        pre = snapshot(world)
        try:
            if name == "rippleback":
                # The operator approves every step; a root that is a task is rolled back, not
                # redone (a redo of the scripted fault would write the fault again).
                await repair(
                    world,
                    built.incident,
                    approve_below_minor=10**12,
                    cancel_root_tasks=any(r.startswith("task:") for r in built.incident.roots),
                )
            else:
                await run_baseline(world, name, built.incident)
        except Exception as exc:  # a strategy that fails is scored on the state it left
            error = f"{type(exc).__name__}: {exc}"[:200]
        after = snapshot(world)
    out = measure(pre, after, twin, built)
    out["seconds"] = round(time.perf_counter() - started, 3)
    out["error"] = error
    return out


async def _run(job: tuple[str, int, int, int]) -> dict[str, Any]:
    family, seed, episode, seed_index = job
    spec = spec_for(family, seed, episode)
    result: dict[str, Any] = {
        "run_id": f"sim-{family.lower()}-{seed}-{episode}",
        "family": family,
        "seed": seed,
        "episode": episode,
        "cluster": f"{family}:{seed_index}",
        "shape": spec.shape,
        "invoices": spec.invoices,
        "released": spec.released,
        "strategies": {},
    }
    for name in STRATEGIES:
        result["strategies"][name] = await run_strategy(spec, name)
    return result


def _one(job: tuple[str, int, int, int]) -> dict[str, Any]:
    _lower_priority()
    logging.disable(logging.WARNING)  # containment logs every fence and quarantine
    return asyncio.run(_run(job))


def jobs(seeds: int, episodes: int, families: Sequence[str]) -> list[tuple[str, int, int, int]]:
    return [
        (family, FIRST_SEED + index + episode * 1000, episode, index)
        for family in families
        for episode in range(episodes)
        for index in range(seeds)
    ]


def _write(path: Path, results: dict[str, Any]) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(results, sort_keys=True) + "\n", encoding="utf-8")
    try:
        temporary.replace(path)
    except PermissionError:
        path.write_text(temporary.read_text(encoding="utf-8"), encoding="utf-8")
        temporary.unlink(missing_ok=True)


def run_campaign(
    output: Path, *, seeds: int = 25, episodes: int = 4, workers: int = 4
) -> dict[str, Any]:
    """Run every (family, seed, episode) job, resuming from `output`; at most four workers."""
    families = tuple(sorted(FAMILY_SHAPE))
    results: dict[str, Any] = {"schema_version": 1, "runs": []}
    if output.exists():
        results = json.loads(output.read_text(encoding="utf-8"))
    done = {run["run_id"]: run for run in results["runs"]}
    pending = [
        job
        for job in jobs(seeds, episodes, families)
        if f"sim-{job[0].lower()}-{job[1]}-{job[2]}" not in done
    ]
    started = time.perf_counter()
    since_write = 0
    with ProcessPoolExecutor(max_workers=max(1, min(4, workers))) as pool:
        for future in as_completed([pool.submit(_one, job) for job in pending]):
            value = future.result()
            done[value["run_id"]] = value
            since_write += 1
            if since_write >= 50:
                results["runs"] = [done[k] for k in sorted(done)]
                _write(output, results)
                since_write = 0
                print(f"runs: {len(done)}", flush=True)
    results["runs"] = [done[k] for k in sorted(done)]
    results["config"] = {
        "mode": "simulation World",
        "seeds": seeds,
        "episodes": episodes,
        "families": list(families),
        "strategies": list(STRATEGIES),
        "shapes": FAMILY_SHAPE,
        "wall_seconds": round(time.perf_counter() - started, 1),
    }
    _write(output, results)
    return results


# ----- summary --------------------------------------------------------------------------------


def _interval(values: list[float], clusters: list[str], seed: int) -> dict[str, float]:
    from paper.stats.analysis import cluster_bootstrap

    low = min(values)
    if low == max(values):  # every run agrees: the interval is the point
        return {"mean": low, "lower": low, "upper": low}
    interval = cluster_bootstrap(values, clusters, seed, n_resamples=2000)
    return {"mean": interval.estimate, "lower": interval.lower, "upper": interval.upper}


def summarize(results: dict[str, Any]) -> dict[str, Any]:
    """Per strategy and per family (and overall): the mean of each metric with its 95% interval."""
    runs = results["runs"]
    groups: dict[str, list[dict[str, Any]]] = {"overall": runs}
    for family in sorted({r["family"] for r in runs}):
        groups[family] = [r for r in runs if r["family"] == family]
    summary: dict[str, Any] = {}
    for strategy in STRATEGIES:
        summary[strategy] = {}
        for group, members in groups.items():
            clusters = [r["cluster"] for r in members]
            cell: dict[str, Any] = {"runs": len(members)}
            for metric in METRICS:
                values = [float(r["strategies"][strategy][metric]) for r in members]
                cell[metric] = _interval(values, clusters, 20261127)
            cell["errors"] = sum(1 for r in members if r["strategies"][strategy]["error"])
            summary[strategy][group] = cell
    return summary


def separation(summary: dict[str, Any], strategy: str = "NC") -> dict[str, Any]:
    """Whether `strategy`'s overall intervals lie wholly below Rippleback's."""
    out: dict[str, Any] = {}
    for metric in ("repair_recall", "healthy_retention"):
        a, b = summary[strategy]["overall"][metric], summary["rippleback"]["overall"][metric]
        out[metric] = {"below": a["upper"] < b["lower"], strategy: a, "rippleback": b}
    return out


def markdown_table(summary: dict[str, Any], group: str) -> str:
    def cell(strategy: str, metric: str, digits: int) -> str:
        c = summary[strategy][group][metric]
        f = f"{{:.{digits}f}}"
        return f"{f.format(c['mean'])} [{f.format(c['lower'])}, {f.format(c['upper'])}]"

    head = (
        "| Strategy | Repair recall | Healthy retention | Wrong records left | Tasks redone | "
        "Effects compensated | Wrong effects left |\n|---|---|---|---|---|---|---|\n"
    )
    rows = [
        f"| {s} | {cell(s, 'repair_recall', 3)} | {cell(s, 'healthy_retention', 3)} | "
        f"{cell(s, 'wrong_records_left', 2)} | {cell(s, 'tasks_redone', 2)} | "
        f"{cell(s, 'effects_compensated', 2)} | {cell(s, 'wrong_effects_left', 2)} |"
        for s in STRATEGIES
    ]
    return head + "\n".join(rows) + "\n"


def per_family_table(summary: dict[str, Any], metric: str) -> str:
    families = sorted(k for k in summary["rippleback"] if k != "overall")
    head = "| Family | Shape | " + " | ".join(STRATEGIES) + " |\n"
    head += "|---|---|" + "---|" * len(STRATEGIES) + "\n"
    rows = []
    for family in families:
        cells = " | ".join(
            f"{summary[s][family][metric]['mean']:.2f} "
            f"[{summary[s][family][metric]['lower']:.2f}, "
            f"{summary[s][family][metric]['upper']:.2f}]"
            for s in STRATEGIES
        )
        rows.append(f"| {family} | {FAMILY_SHAPE[family]} | {cells} |")
    return head + "\n".join(rows) + "\n"


def load_results(path: Path) -> dict[str, Any]:
    """Read a results file; a `.gz` file is the compressed copy kept in the repository."""
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            loaded: dict[str, Any] = json.load(handle)
        return loaded
    value: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return value


def write_report(results: dict[str, Any], markdown: Path | None, summary_out: Path) -> None:
    summary = summarize(results)
    check = separation(summary)
    summary_out.write_text(
        json.dumps({"summary": summary, "negative_control": check}, indent=1, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )
    if markdown is None:
        return
    sections = ["### Overall (1,600 runs)\n", markdown_table(summary, "overall")]
    for metric, title in (
        ("repair_recall", "Repair recall by family"),
        ("healthy_retention", "Healthy retention by family"),
        ("wrong_records_left", "Wrong records left by family"),
        ("tasks_redone", "Tasks redone by family"),
        ("effects_compensated", "Effects compensated by family"),
    ):
        sections += [f"\n### {title}\n", per_family_table(summary, metric)]
    block = "\n".join(sections)
    text = markdown.read_text(encoding="utf-8")
    start, end = "<!-- RESULTS:START -->", "<!-- RESULTS:END -->"
    head, rest = text.split(start, 1)
    tail = rest.split(end, 1)[1]
    markdown.write_text(f"{head}{start}\n{block}\n{end}{tail}", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Baseline campaign on the simulation World")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("--output", type=Path, required=True)
    run.add_argument("--seeds", type=int, default=25)
    run.add_argument("--episodes", type=int, default=4)
    run.add_argument("--workers", type=int, default=4)
    rep = sub.add_parser("report")
    rep.add_argument("--input", type=Path, required=True)
    rep.add_argument("--summary", type=Path, required=True)
    rep.add_argument("--markdown", type=Path)
    args = parser.parse_args()
    if args.command == "run":
        results = run_campaign(
            args.output, seeds=args.seeds, episodes=args.episodes, workers=args.workers
        )
        print(f"campaign runs: {len(results['runs'])}")
    else:
        results = load_results(args.input)
        write_report(results, args.markdown, args.summary)
        print(json.dumps(separation(summarize(results)), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
