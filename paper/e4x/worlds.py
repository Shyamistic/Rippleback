"""Real-run value assignments consistent with a log (X12b).

A record version carries one value per *cell*: cell 0 is ``mx``, standing for every field no
predicate in the log names (fields only matter through predicates and through "the version
differs"), then one cell per field some predicate names. Values are 0 or 1. A create sets every
cell, an update sets any of its mutable cells or leaves it to be inherited from the base version,
and never sets an immutable cell (an update cannot change an immutable field, tools.md 4.3). A
delete writes a tombstone: the flag ``"T"`` followed by the cells of the version it deletes.

A predicate has one constant per field it names. It matches a row when each named cell equals the
constant. A log is *realizable* when some assignment of values and constants makes every logged
result set exactly the matching live rows. ``first_world`` decides that; ``all_worlds`` lists
every assignment, which is the set of real-run behaviours consistent with the log.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
from itertools import product
from typing import Any

Ops = tuple[tuple[Any, ...], ...]
TOMB = "T"
INH = None  # an update leaves this cell to be inherited from its base version


def build(
    ops: Ops, keys: dict[int, Any], seeds: tuple[tuple[str, int], ...]
) -> tuple[dict[str, tuple[int, str, str | None]], list[tuple[int, int, tuple[int, ...], tuple[str, ...], frozenset[str]]]]:
    """Per version (key, op, base) and per predicate read (op index, table, fields, candidate
    versions that are live rows of the table at that point, logged result)."""
    live = {kid: vid for vid, kid in seeds}
    vinfo: dict[str, tuple[int, str, str | None]] = {vid: (kid, "seed", None) for vid, kid in seeds}
    preds = []
    for i, op in enumerate(ops):
        if op[0] == "write":
            _, _, kind, kid, vid, base = op
            vinfo[vid] = (kid, kind, base)
            if kind == "delete":
                live.pop(kid, None)
            else:
                live[kid] = vid
        elif op[0] == "pred":
            _, _, tab, fids, res = op
            cands = tuple(live[k] for k in sorted(live) if keys[k][0] == tab)
            preds.append((i, tab, fids, cands, frozenset(res)))
    return vinfo, preds


def referenced(ops: Ops) -> dict[int, tuple[int, ...]]:
    """Fields some predicate on the table names, ascending."""
    out: dict[int, set[int]] = defaultdict(set)
    for op in ops:
        if op[0] == "pred":
            out[op[2]].update(op[3])
    return {tab: tuple(sorted(f)) for tab, f in out.items()}


def first_world(
    ops: Ops, keys: dict[int, Any], tabs: dict[int, Any], seeds: tuple[tuple[str, int], ...]
) -> dict[Any, int] | None:
    """One assignment explaining every predicate result, or None. Mutable cells are free here
    (an update may set them), so this is existence of a consistent real run."""
    vinfo, preds = build(ops, keys, seeds)
    if not preds:
        return {}
    cls = {tab: dict(fields) for tab, fields in tabs.items()}

    def cell(vid: str, fid: int, tab: int) -> tuple[str, int]:
        while True:
            _, kind, base = vinfo[vid]
            if kind == "update" and cls[tab][fid] == "i" and base is not None:
                vid = base
            else:
                return (vid, fid)

    order: list[Any] = []
    seen: set[Any] = set()
    cons = []
    for i, tab, fids, cands, res in preds:
        if not res <= set(cands):
            return None
        if not fids:
            if res != set(cands):
                return None
            continue
        cvars = {v: [cell(v, f, tab) for f in fids] for v in cands}
        pvars = [("c", i, f) for f in fids]
        allv = pvars + [x for xs in cvars.values() for x in xs]
        for x in allv:
            if x not in seen:
                seen.add(x)
                order.append(x)
        cons.append((allv, pvars, cvars, res))
    if not cons:
        return {}
    pos = {v: n for n, v in enumerate(order)}
    check_at: dict[int, list[Any]] = defaultdict(list)
    for c in cons:
        check_at[max(pos[x] for x in c[0])].append(c)
    asg: dict[Any, int] = {}

    def ok(c: Any) -> bool:
        _, pvars, cvars, res = c
        for v, vs in cvars.items():
            hit = all(asg[x] == asg[p] for x, p in zip(vs, pvars, strict=True))
            if hit != (v in res):
                return False
        return True

    def dfs(n: int) -> bool:
        if n == len(order):
            return True
        for bit in (0, 1):
            asg[order[n]] = bit
            if all(ok(c) for c in check_at.get(n, ())) and dfs(n + 1):
                return True
        del asg[order[n]]
        return False

    return dict(asg) if dfs(0) else None


class Layout:
    """Cells per table: ``cells[tab]`` is the fields after ``mx``; ``mutable[tab][p]`` tells
    whether cell p (0 is mx) may be set by an update."""

    def __init__(self, ops: Ops, keys: dict[int, Any], tabs: dict[int, Any]) -> None:
        self.rf = referenced(ops)
        self.tab_of_key = {k: v[0] for k, v in keys.items()}
        cls = {tab: dict(f) for tab, f in tabs.items()}
        self.mutable: dict[int | None, tuple[bool, ...]] = {None: (True,)}
        for tab, fids in self.rf.items():
            self.mutable[tab] = (True, *(cls[tab][f] == "m" for f in fids))

    def cells_of(self, tab: int | None) -> int:
        return len(self.mutable.get(tab, (True,)))


World = tuple[dict[str, tuple[Any, ...]], dict[str, tuple[Any, ...]], dict[int, tuple[int, ...]]]


def all_worlds(
    ops: Ops,
    keys: dict[int, Any],
    tabs: dict[int, Any],
    seeds: tuple[tuple[str, int], ...],
    observed: Any = None,
) -> list[World]:
    """Every real run consistent with the log, as (resolved values, outputs, constants).

    ``outputs[v]`` is what the writer's function returned (None for inherit), so a re-run of the
    same function on a different base can resolve differently."""
    lay = Layout(ops, keys, tabs)
    vinfo, preds = build(ops, keys, seeds)
    pred_at = {p[0]: p for p in preds}
    out: list[World] = []
    res: dict[str, tuple[Any, ...]] = {}
    outs: dict[str, tuple[Any, ...]] = {}
    consts: dict[int, tuple[int, ...]] = {}

    def table(kid: int) -> int | None:
        return lay.tab_of_key[kid]

    def create_choices(tab: int | None) -> Iterator[tuple[int, ...]]:
        n = lay.cells_of(tab)
        for bits in product((0, 1), repeat=n):
            yield bits

    def update_choices(tab: int | None) -> Iterator[tuple[Any, ...]]:
        mut = lay.mutable.get(tab, (True,))
        domains = []
        for p, m in enumerate(mut):
            if not m:
                domains.append((INH,))
            else:
                domains.append((INH, 0, 1))
        return product(*domains)

    def pick(vid: str, choices: Iterator[Any]) -> Iterator[Any]:
        if observed is None or vid in observed:
            return choices
        return iter([next(choices)])

    def step(i: int) -> None:
        if i == len(ops):
            out.append((dict(res), dict(outs), dict(consts)))
            return
        op = ops[i]
        if op[0] == "write":
            _, _, kind, kid, vid, base = op
            tab = table(kid)
            if kind == "create":
                for o in pick(vid, create_choices(tab)):
                    res[vid] = outs[vid] = o
                    step(i + 1)
            elif kind == "update":
                assert base is not None
                for o in pick(vid, update_choices(tab)):
                    outs[vid] = o
                    res[vid] = tuple(b if x is INH else x for b, x in zip(res[base], o, strict=True))
                    step(i + 1)
            else:  # a tombstone keeps the row it deletes (soft delete): TOMB, then the base cells
                assert base is not None
                res[vid] = (TOMB, *res[base])
                outs[vid] = (TOMB,)
                step(i + 1)
            del res[vid], outs[vid]
        elif op[0] == "pred":
            _, _, tab, fids, result = op
            _, _, _, cands, _ = pred_at[i]
            pos = [1 + lay.rf[tab].index(f) for f in fids]
            for k in product((0, 1), repeat=len(fids)):
                hit = {v for v in cands if all(res[v][p] == c for p, c in zip(pos, k, strict=True))}
                if hit == set(result):
                    consts[i] = k
                    step(i + 1)
            consts.pop(i, None)
        else:
            step(i + 1)

    def seeds_from(n: int) -> None:
        if n == len(seeds):
            step(0)
            return
        vid, kid = seeds[n]
        for o in pick(vid, create_choices(table(kid))):
            res[vid] = outs[vid] = o
            seeds_from(n + 1)
        del res[vid], outs[vid]

    seeds_from(0)
    return out
