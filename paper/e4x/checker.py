"""E4-X: exhaustive bounded check of Theorem 1 (work item X12b).

    python paper/e4x/checker.py --strict                quick bound, used by `make check`
    python paper/e4x/checker.py --full [--write]        every full bound, resumable
    python paper/e4x/checker.py --full --bound S4       one bound
    python paper/e4x/checker.py --full --fresh          discard saved progress first

Progress lives in runs/e4x/<bound>/units.jsonl (untracked); an interrupted full run continues
where it stopped. ``--write`` regenerates paper/results/e4x.json from the saved progress.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import bounds  # noqa: E402
import core  # noqa: E402
import gen  # noqa: E402
import report  # noqa: E402
import runner  # noqa: E402

ROOT = HERE.parents[1]
RUNS = ROOT / "runs" / "e4x"
FULL_BOUNDS = ("S3", "S4", "S5")


def machine() -> dict[str, Any]:
    name = platform.processor()
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor).Name"],
            capture_output=True, text=True, timeout=20, check=False,
        ).stdout.strip()
        name = out or name
    except (OSError, subprocess.SubprocessError):
        pass
    import os

    return {
        "cpu": name,
        "logical_cpus": os.cpu_count(),
        "os": platform.platform(),
        "python": platform.python_version(),
    }


def git_commit() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False
        ).stdout.strip()
    except OSError:
        return ""


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--bound", action="append", help="full bound name; default all")
    ap.add_argument("--workers", type=int, default=runner.default_workers())
    ap.add_argument("--fresh", action="store_true")
    ap.add_argument("--write", action="store_true", help="write paper/results/e4x.json")
    ap.add_argument("--strict", action="store_true", help="any minimality gap fails the run (every gap does, since revision 2.2)")
    args = ap.parse_args()
    cfg_quick = core.Cfg(schema="all")
    if not args.full:
        B = bounds.QUICK
        t0 = time.time()
        shutil.rmtree(RUNS / "quick", ignore_errors=True)
        res = runner.run(B, cfg_quick, RUNS / "quick", min(args.workers, 8), depth=1, log=lambda *_: None)
        out = report.summarise(B, res, time.time() - t0)
        print(json.dumps(report.brief(out), indent=2))
        raise SystemExit(report.exit_code(out, args.strict))
    names = args.bound or list(FULL_BOUNDS)
    results = []
    started = time.time()
    for name in names:
        B = bounds.BY_NAME[name]
        d = RUNS / name
        if args.fresh:
            shutil.rmtree(d, ignore_errors=True)
        t0 = time.time()
        res = runner.run(B, core.Cfg(omit=True, strict_task_roots=True), d, args.workers, depth=report.depth_for(B))
        results.append(report.summarise(B, res, time.time() - t0))
        print(json.dumps(report.brief(results[-1]), indent=2), flush=True)
    final = report.assemble(results, machine(), git_commit(), time.time() - started)
    if args.write:
        path = ROOT / "paper" / "results" / "e4x.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(final, indent=2) + "\n", encoding="utf-8")
        print("wrote", path)
    raise SystemExit(report.exit_code(results[-1], args.strict))


if __name__ == "__main__":
    main()
