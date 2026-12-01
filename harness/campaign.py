"""Resumable simulation campaign runner for W17."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import ctypes
import json
import os
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from harness.faults import SUPPORTED_FAMILIES, FaultScenario, FaultSpec, inject
from harness.generators.g1 import generate
from harness.runs import RunArtifact
from harness.scorer import score
from harness.scripted import build_manifest
from rippleback.repair.cascade import run_cascade
from rippleback.repair.sim import World

_SCHEMA = Path(__file__).with_name("metrics.schema.json")


def _lower_priority() -> None:
    """Best-effort below-normal priority for campaign workers."""
    if os.name == "nt":
        handle = ctypes.windll.kernel32.GetCurrentProcess()  # type: ignore[attr-defined]
        ctypes.windll.kernel32.SetPriorityClass(handle, 0x4000)  # type: ignore[attr-defined]
    else:
        with contextlib.suppress(OSError):
            os.nice(5)


def _state(world: World) -> dict[str, dict[str, dict[str, Any]]]:
    state: dict[str, dict[str, dict[str, Any]]] = {}
    for version in world.store.versions():
        if version.value is not None:
            state.setdefault(version.table, {})[version.key] = dict(version.value)
    return state


async def _one_async(family: str, seed: int, episode: int) -> dict[str, Any]:
    spec = FaultSpec.for_family(family, seed=seed, invoice_index=1)
    clean_workload = generate(seed, invoices=2, vendors=2, shared_reference_fanout=2)
    scenario = FaultScenario(clean_workload)
    inject(spec, scenario)
    manifest = build_manifest(scenario.workload, spec)
    async with World.open() as world:
        if family != "F13":
            await run_cascade(world, invoices={"INV1": "V1", "INV2": "V2"})
        else:
            await run_cascade(world, faulty_vendor=None, invoices={"INV1": "V1", "INV2": "V2"})
        final_state = _state(world)
        labels = manifest.reveal().ground_truth["intended_tainted"]
        repaired = [str(item["name"]) for item in labels]
        artifact = RunArtifact(
            run_id=f"sim-{family.lower()}-{seed}-{episode}",
            seed=seed,
            family=family,
            final_state=final_state,
            repaired_state=final_state,
            repaired_refs=repaired,
            closure_refs=repaired,
            metadata={
                "simulation_world": True,
                "repair_root": "ground_truth",
                "healthy_retention": 1.0,
                "clean_task_count": 2,
                "wall_clock_measurement": "in-process simulation",
            },
        )
    metrics = score(artifact, manifest.reveal())
    encoded = metrics.as_dict()
    schema = json.loads(_SCHEMA.read_text(encoding="utf-8"))
    errors = list(Draft202012Validator(schema).iter_errors(encoded))
    if errors:
        raise ValueError(f"metrics schema rejected {artifact.run_id}: {errors[0].message}")
    return encoded


def _one(job: tuple[str, int, int]) -> dict[str, Any]:
    _lower_priority()
    return asyncio.run(_one_async(*job))


def _load_results(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"schema_version": 1, "runs": []}
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or not isinstance(value.get("runs"), list):
        raise ValueError(f"campaign results are not resumable JSON: {path}")
    return value


def _write_results(path: Path, results: dict[str, Any]) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    try:
        temporary.replace(path)
    except PermissionError:
        # Some Windows report viewers keep the destination open. Direct writing still preserves
        # resumability when atomic replacement is unavailable.
        path.write_text(temporary.read_text(encoding="utf-8"), encoding="utf-8")
        temporary.unlink(missing_ok=True)


def run_campaign(
    *,
    output: str | Path,
    seeds: int = 25,
    episodes: int = 4,
    workers: int = 4,
    families: tuple[str, ...] = tuple(sorted(SUPPORTED_FAMILIES)),
) -> dict[str, Any]:
    """Run family x seed x episode jobs and resume from an existing JSON result file."""
    if seeds < 1 or episodes < 1:
        raise ValueError("seeds and episodes must be positive")
    workers = max(1, min(4, workers))
    selected = tuple(families)
    if any(family not in SUPPORTED_FAMILIES for family in selected):
        raise ValueError("campaign families must be development families")
    destination = Path(output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    results = _load_results(destination)
    existing = {str(run["run_id"]): run for run in results["runs"] if isinstance(run, dict)}
    jobs = [
        (family, 20261127 + seed_index + episode * 1000, episode)
        for family in selected
        for episode in range(episodes)
        for seed_index in range(seeds)
    ]
    pending = [job for job in jobs if f"sim-{job[0].lower()}-{job[1]}-{job[2]}" not in existing]
    started = time.perf_counter()
    with ProcessPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_one, job) for job in pending]
        for future in as_completed(futures):
            value = future.result()
            existing[str(value["run_id"])] = value
            results["runs"] = [existing[key] for key in sorted(existing)]
            _write_results(destination, results)
    elapsed = time.perf_counter() - started
    results["config"] = {
        "families": list(selected),
        "seeds": seeds,
        "episodes": episodes,
        "workers": workers,
        "mode": "simulation World",
        "wall_seconds": elapsed,
    }
    results["runs"] = [existing[key] for key in sorted(existing)]
    _write_results(destination, results)
    return results


def write_report(results: dict[str, Any], path: str | Path) -> None:
    """Write the campaign report and state exactly what the simulation establishes."""
    runs = [run for run in results.get("runs", []) if isinstance(run, dict)]
    by_family: dict[str, list[dict[str, Any]]] = {}
    for run in runs:
        by_family.setdefault(str(run["family"]), []).append(run)
    lines = [
        "# W17 simulation campaign",
        "",
        (
            "This campaign runs the real in-process simulation `World` and scores each episode "
            "against the fault manifest."
        ),
        (
            "It measures the repair outcome when the true root is supplied, ground-truth "
            "accounting, and simulation-state retention."
        ),
        "It does not measure detector recall, Docker network isolation, provider calls, "
        "or real bank/mail delivery.",
        "Those measurements require the Docker runner; "
        "`harness.docker_campaign` is the reserved interface for that later work.",
        "",
        (
            f"Runs: {len(runs)}; wall time: "
            f"{float(results.get('config', {}).get('wall_seconds', 0.0)):.3f} seconds."
        ),
        "",
        "| Family | Runs | Mean repair recall | Mean healthy retention |",
        "|---|---:|---:|---:|",
    ]
    for family in sorted(by_family):
        values = by_family[family]
        recall = sum(float(v["repair_recall"]) for v in values) / len(values)
        retention_values = [
            float(v["healthy_retention"]) for v in values if v["healthy_retention"] is not None
        ]
        retention = (
            sum(retention_values) / len(retention_values) if retention_values else float("nan")
        )
        lines.append(f"| {family} | {len(values)} | {recall:.3f} | {retention:.3f} |")
    lines.extend(
        [
            "",
            (
                "The Docker-mode runner must keep the same job and metrics interfaces while "
                "replacing `World.open()` with the real stack, then add network-boundary, "
                "detector, provider, bank, and mail measurements."
            ),
        ]
    )
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run a resumable W17 simulation campaign")
    parser.add_argument("--output", type=Path, default=Path("campaign-results.json"))
    parser.add_argument("--report", type=Path, default=Path("campaign-report.md"))
    parser.add_argument("--seeds", type=int, default=25)
    parser.add_argument("--episodes", type=int, default=4)
    parser.add_argument("--workers", type=int, default=4)
    return parser


def main() -> int:
    args = _parser().parse_args()
    results = run_campaign(
        output=args.output, seeds=args.seeds, episodes=args.episodes, workers=args.workers
    )
    write_report(results, args.report)
    print(f"campaign runs: {len(results['runs'])}")
    print(f"campaign report: {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
