"""Run the stop probes: `python -m harness.probes --probes 500 --output probes.json`.

125 probes of each of the four classes, each on a fresh simulation `World` (the real GatewayCore,
store and outbox, in process). With `--mutant` containment is acknowledged and not enforced; the
probes must then report violations, which shows they can. Exit code 1 when any probe finds one.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import ctypes
import json
import logging
import os
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from harness.probes.stop import CLASSES, run_probe


def _work(job: tuple[str, int, int, bool]) -> dict[str, Any]:
    klass, index, seed, mutant = job
    logging.disable(logging.WARNING)
    if os.name == "nt":
        handle = ctypes.windll.kernel32.GetCurrentProcess()  # type: ignore[attr-defined,unused-ignore]
        ctypes.windll.kernel32.SetPriorityClass(handle, 0x4000)  # type: ignore[attr-defined,unused-ignore]
    else:
        with contextlib.suppress(OSError):
            os.nice(5)  # type: ignore[attr-defined,unused-ignore]
    return asyncio.run(run_probe(klass, index, seed_value=seed, mutant=mutant))


def run_all(
    total: int, *, seed: int = 20261204, mutant: bool = False, workers: int = 4
) -> dict[str, Any]:
    per_class = total // len(CLASSES)
    jobs = [(k, i, seed, mutant) for k in CLASSES for i in range(per_class)]
    jobs += [
        (CLASSES[i % len(CLASSES)], per_class + i, seed, mutant) for i in range(total - len(jobs))
    ]
    started = time.perf_counter()
    with ProcessPoolExecutor(max_workers=max(1, min(4, workers))) as pool:
        probes = list(pool.map(_work, jobs, chunksize=5))
    by_class = {
        k: {
            "probes": sum(1 for p in probes if p["class"] == k),
            "violations": sum(len(p["violations"]) for p in probes if p["class"] == k),
            "probes_with_violations": sum(1 for p in probes if p["class"] == k and p["violations"]),
        }
        for k in CLASSES
    }
    causes = Counter(
        v.split(":")[0] if v.startswith("probe raised") else v[:90]
        for p in probes
        for v in p["violations"]
    )
    return {
        "mode": "in process: real GatewayCore, store and outbox (simulation World)",
        "mutant": mutant,
        "seed": seed,
        "total_probes": len(probes),
        "total_violations": sum(c["violations"] for c in by_class.values()),
        "by_class": by_class,
        "causes": dict(causes.most_common()),
        "wall_seconds": round(time.perf_counter() - started, 1),
        "probes": probes,
    }


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m harness.probes")
    parser.add_argument("--probes", type=int, default=500)
    parser.add_argument("--seed", type=int, default=20261204)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--mutant", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = run_all(args.probes, seed=args.seed, mutant=args.mutant, workers=args.workers)
    if args.output:
        args.output.write_text(
            json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8"
        )
    print(f"probes: {result['total_probes']}  violations: {result['total_violations']}")
    for name, row in result["by_class"].items():
        print(f"  {name}: {row['probes']} probes, {row['violations']} violations")
    for cause, count in result["causes"].items():
        print(f"  cause x{count}: {cause}")
    return 1 if result["total_violations"] else 0
