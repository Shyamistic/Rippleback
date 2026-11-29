"""Parallel, resumable driver for one bound (X12b).

The log tree of a bound is cut into *units*: every path of `depth` moves is one unit (the subtree
under it), and one more unit holds the logs shorter than `depth` moves. Units are independent, so
they run in a process pool, and each finished unit is appended as one line to ``units.jsonl``. A
re-run reads that file, skips finished units and checks that the bound, the options and the code
are the ones the file was started with, so an interrupted run resumes without double counting.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import multiprocessing as mp
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import core  # noqa: E402
import gen  # noqa: E402

ROOT = HERE.parents[1]
CODE_FILES = [
    *sorted(HERE.glob("*.py")),
    *sorted((ROOT / "rippleback" / "closure").glob("*.py")),
    ROOT / "verify" / "rb_verify" / "closure.py",
    ROOT / "contracts" / "events.schema.json",
]


def code_hash() -> str:
    h = hashlib.sha256()
    for p in CODE_FILES:
        h.update(p.name.encode())
        h.update(p.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()[:16]


def _work(job: tuple[dict[str, Any], dict[str, Any], str, tuple[int, ...] | None, int]) -> tuple[str, dict[str, Any], float]:
    bound_d, cfg_d, uid, path, depth = job
    B = gen.Bound(**{**bound_d, "protos": tuple(bound_d["protos"])})
    cfg = core.Cfg(**cfg_d)
    S = core.Stats()
    t0 = time.perf_counter()
    nodes = gen.shallow(B, depth) if path is None else gen.walk(gen.node_at(path, B), B)
    for st in nodes:
        core.process(st, cfg, S)
    return uid, S.dump(), time.perf_counter() - t0


def run(
    B: gen.Bound,
    cfg: core.Cfg,
    state_dir: Path,
    workers: int,
    depth: int = 2,
    log: Any = print,
) -> dict[str, Any]:
    """Run (or resume) the bound; returns the merged result. Raises if a worker dies, leaving the
    finished units on disk so the next call resumes."""
    state_dir.mkdir(parents=True, exist_ok=True)
    f = state_dir / "units.jsonl"
    head = {"bound": dataclasses.asdict(B), "cfg": dataclasses.asdict(cfg), "depth": depth, "code": code_hash()}
    done: dict[str, tuple[dict[str, Any], float]] = {}
    sessions: list[dict[str, Any]] = []
    if f.exists() and f.stat().st_size:
        lines = f.read_text("utf-8").splitlines()
        if json.loads(lines[0]) != json.loads(json.dumps(head)):
            raise SystemExit(f"{f} was started with a different bound, option or code; rerun with --fresh")
        for ln in lines[1:]:
            if ln.strip():
                try:
                    rec = json.loads(ln)
                except json.JSONDecodeError:  # a line cut by a crash: that unit is redone
                    continue
                if "session" in rec:
                    sessions.append(rec["session"])
                else:
                    done[rec["unit"]] = (rec["dump"], rec["secs"])
    else:
        f.write_text(json.dumps(head) + "\n", "utf-8")
    paths = gen.units(B, depth)
    todo = [("S", None)] + [(",".join(map(str, p)), p) for p in paths]
    todo = [(u, p) for u, p in todo if u not in done]
    log(f"[{B.name}] {len(paths) + 1} units, {len(done)} done, {len(todo)} to run, {workers} workers")
    bd, cd = dataclasses.asdict(B), dataclasses.asdict(cfg)
    t0 = time.time()
    if todo:
        with ProcessPoolExecutor(workers, mp_context=mp.get_context("spawn")) as pool, f.open("a", encoding="utf-8") as out:
            futs = [pool.submit(_work, (bd, cd, u, p, depth)) for u, p in todo]
            for n, fut in enumerate(as_completed(futs), 1):
                uid, dump, secs = fut.result()
                out.write(json.dumps({"unit": uid, "dump": dump, "secs": secs}) + "\n")
                out.flush()
                done[uid] = (dump, secs)
                if n % max(1, len(todo) // 100) == 0 or n == len(todo):
                    el = time.time() - t0
                    log(f"[{B.name}] {n}/{len(todo)} units, {el / 60:.1f} min, eta {el / n * (len(todo) - n) / 60:.1f} min")
    if todo:
        sessions.append({"seconds": round(time.time() - t0, 1), "workers": workers, "units": len(todo)})
        with f.open("a", encoding="utf-8") as out:
            out.write(json.dumps({"session": sessions[-1]}) + "\n")
    merged = core.Stats()
    for dump, _ in done.values():
        merged.merge(dump)
    return {
        "stats": merged.dump(),
        "units": len(done),
        "cpu_seconds": sum(s for _, s in done.values()),
        "sessions": sessions,
        "wall_seconds": sum(x["seconds"] for x in sessions),
    }


def default_workers() -> int:
    return max(1, min(14, (os.cpu_count() or 2) - 2))
