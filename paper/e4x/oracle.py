"""Counterfactual oracle for Theorem 1 (X12b).

For one log and one root it enumerates every black-box behaviour consistent with the log, runs the
real run and the counterfactual run side by side, and returns the union ``U`` of the *differing
sets* ``D`` over all behaviours. A closure ``C`` is sound when ``D <= C`` for every behaviour,
which is ``U <= C``; every member has a witness when ``C <= U``. So ``C == U`` is soundness and
minimality together.

Model (theory.tex section 3). A task is a function from the inputs it has received so far to its
next output. Every object has a value over {0, 1} (a record version has a tuple of cells, see
worlds.py) or is absent. A behaviour is a real run consistent with the log (``worlds.all_worlds``)
plus a counterfactual run in which the root differs from its real value. In the counterfactual run
a task whose inputs so far all equal their real values returns its real output (same function, same
inputs). A task that has received a different input may return any value, or nothing: commission
faults add outputs, so an output may be missing in the counterfactual, and no output appears that
the real run lacks. Two functions are one behaviour when they agree on the (at most two) input
vectors the two runs present, which is exact because the pair of runs depends on a function only
through those values. A scalar output no task can observe differently is relabelled to 0 in the
real run.

An object differs when its value differs or it exists in one run only. A task differs when it runs
in one run only or any input it received differs. A predicate read's input is the set of matching
rows with their values, recomputed in the counterfactual run from the counterfactual rows. A queue
claim names the same item in both runs (A5, A9'). A task root does not run in the counterfactual
run (theory.tex, clean value of a task).

``omit=True`` additionally lets a task that has received a different input create, in the
counterfactual run only, a key a later lookup finds missing in the real run: an omission, outside
the commission class, accounted separately in ``Uo``.
"""

from __future__ import annotations

from itertools import product
from typing import Any

import emit
import worlds

TOMB = worlds.TOMB
NONE = "-"  # a key with no live version


class Oracle:
    def __init__(
        self,
        ops: tuple[tuple[Any, ...], ...],
        keys: dict[int, Any],
        tabs: dict[int, Any],
        seeds: tuple[tuple[str, int], ...],
        patch: dict[int, int | None] | None = None,
        prune: bool = True,
    ) -> None:
        self.ops, self.seeds = ops, seeds
        self.keys = {k: ((patch or {}).get(k, v[0]), *v[1:]) for k, v in keys.items()}
        self.refs = emit.objects(ops, seeds)
        self.bit = {r: 1 << i for i, r in enumerate(self.refs)}
        self.lay = worlds.Layout(ops, self.keys, tabs)
        self.observed, self.consumed = self._consumers(prune)
        self.worlds = worlds.all_worlds(ops, self.keys, tabs, seeds, self.observed)
        self.vinfo, preds = worlds.build(ops, self.keys, seeds)
        self.pred_at = {p[0]: p for p in preds}
        self.tasks = sorted({int(r[6:]) for r in self.refs if r.startswith("task:T")})
        self.first_op = {t: next(i for i, o in enumerate(ops) if o[1] == t) for t in self.tasks if any(o[1] == t for o in ops)}
        self._dom: dict[Any, list[Any]] = {}
        self.cops = [self._compile(i, op) for i, op in enumerate(ops)]
        self._real = [self._real_run(w) for w in self.worlds]

    def _consumers(self, prune: bool) -> tuple[set[str] | None, set[str] | None]:
        """Objects something later can observe. A version is observed by a later lookup, update
        or delete of its key (the counterfactual run may serve any earlier version), a later
        predicate read of its table, or a derived_from. An unobserved output cannot change what
        anything else sees, so one differing choice (and one absent choice) stand for all of its
        choices: D <= C is monotone in D, so the largest D is the only one to check."""
        if not prune:
            return None, None
        ops = self.ops
        obs: set[str] = set()
        cons: set[str] = set()
        for i, op in enumerate(ops):
            k = op[0]
            if k == "write":
                kid, vid = op[3], op[4]
                for j in range(i + 1, len(ops)):
                    o = ops[j]
                    if (
                        (o[0] == "get" and kid in o[2])
                        or (o[0] == "write" and o[3] == kid)
                        or (o[0] == "pred" and o[2] == self.keys[kid][0])
                    ):
                        obs.add(vid)
                        break
            elif k in ("tool", "toolerr"):
                for r in op[2] if k == "tool" else op[3]:
                    obs.add(r[8:] if r.startswith("version:") else r)
                    cons.add(r if ":" in r else f"version:{r}")
            elif k == "claim":
                cons.add(op[2])
            elif k == "deliver":
                cons.add(f"message:m{op[2]}")
        for vid, kid in self.seeds:
            if any(
                (o[0] == "get" and kid in o[2])
                or (o[0] == "write" and o[3] == kid)
                or (o[0] == "pred" and o[2] == self.keys[kid][0])
                for o in ops
            ):
                obs.add(vid)
        return obs, cons

    def _scalar(self, ref: str) -> list[Any]:
        if self.consumed is not None and ref not in self.consumed:
            return [1, None]  # nothing reads it: 0 (same) is dominated by 1 (differs)
        return [0, 1, None]

    def _kid_of(self, vid: str) -> int:
        return self.vinfo[vid][0]

    def _compile(self, i: int, op: tuple[Any, ...]) -> tuple[Any, ...]:
        k, t = op[0], op[1]
        if k == "start":
            return (k, t, f"config:C{op[2]}")
        if k == "doc":
            return (k, t, f"document:D{op[2]}")
        if k == "claim":
            return (k, t, op[2])
        if k == "deliver":
            return (k, t, f"message:m{op[2]}")
        if k == "get":
            return (k, t, op[2])
        if k == "pred":
            tab, fids = op[2], op[3]
            pos = tuple(1 + self.lay.rf[tab].index(f) for f in fids)
            kids = tuple(kid for kid, info in sorted(self.keys.items()) if info[0] == tab)
            return (k, t, pos, kids)
        if k == "tool":
            return (k, t, op[2])
        if k == "toolerr":
            return (k, t, op[2] == "RB_NOT_FOUND", tuple(f"version:{v}" for v in op[3]))
        if k == "write":
            _, _, kind, kid, vid, base = op
            ref = f"version:{vid}"
            return (k, t, kind, kid, vid, ref, self.bit[ref], self.keys[kid][0])
        if k == "send":
            ref = f"message:m{op[2]}"
            return (k, t, ref, self.bit[ref])
        if k == "effect":
            ref = f"effect:e{op[2]}"
            return (k, t, ref, self.bit[ref])
        ref = f"task:T{op[2]}"
        return (k, t, op[2], self.bit[ref])

    def _real_run(self, w: worlds.World) -> tuple[list[Any], dict[str, Any]]:
        """The real slot of every op and the real value of every object."""
        res = w[0]
        rv: dict[str, Any] = {f"version:{v}": c for v, c in res.items()}
        for r in self.refs:
            if not r.startswith(("version:", "task:")):
                rv[r] = 0
        slots: list[Any] = []
        for i, op in enumerate(self.ops):
            k = op[0]
            if k in ("start", "doc", "claim", "deliver"):
                slots.append(0)
            elif k == "get":
                per = []
                for kid in op[2]:
                    v = next((x for x in op[3] if self._kid_of(x) == kid), None)
                    per.append(NONE if v is None else res[v])
                slots.append(tuple(per))
            elif k == "pred":
                slots.append(frozenset((self._kid_of(v), res[v]) for v in op[4]))
            elif k == "tool":
                slots.append(tuple(rv[r] for r in op[2]))
            elif k == "toolerr":
                if op[2] == "RB_NOT_FOUND":
                    slots.append(slots[i - 1])
                else:
                    slots.append(tuple(rv[f"version:{v}"] for v in op[3]))
            else:
                slots.append(None)
        return slots, rv

    def _write_domain(self, kind: str, tab: int | None, base: Any) -> list[Any]:
        n = self.lay.cells_of(tab)
        if kind == "create":
            return [*product((0, 1), repeat=n), None]
        if kind == "delete":
            return [(TOMB, *base), None]
        key = (tab, base)
        if key not in self._dom:
            mut = self.lay.mutable.get(tab, (True,))
            domains = [
                (None,) if not m else ((None, 0, 1))
                for p, m in enumerate(mut)
            ]
            seen: dict[Any, None] = {}
            for o in product(*domains):
                seen.setdefault(tuple(b if x is None else x for b, x in zip(base, o, strict=True)), None)
            self._dom[key] = [*seen, None]
        return self._dom[key]

    def run(self, root: str, cmask: int = -1, omit: bool = False, trace: bool = False, strict: bool = False) -> dict[str, Any]:
        """Union of differing sets over all behaviours consistent with the log."""
        ncm = ~cmask
        out: dict[str, Any] = {"U": 0, "Uv": 0, "Uo": 0, "Uf": 0, "leaves": 0, "leaves_o": 0, "leaves_f": 0, "worlds": len(self.worlds), "witness": None}
        n = len(self.ops)
        cops = self.cops
        bit = self.bit
        keys = self.keys
        tasks = self.tasks
        tbit = {t: bit[f"task:T{t}"] for t in tasks}
        is_task_root = root.startswith("task:")
        for wi, w in enumerate(self.worlds):
            rslots, rv = self._real[wi]
            res, outs, consts = w
            cfv: dict[str, Any] = dict(rv)
            chain: dict[int, list[str]] = {kid: [f"version:{v}"] for v, kid in self.seeds}
            absent = {t: False for t in tasks}
            taint = {t: False for t in tasks}
            if is_task_root:
                if strict:  # theory.tex: the clean value of a task is "T does not run"
                    absent[int(root[6:])] = True
                else:  # closure_spec R5(a): T starts with a different input, so any behaviour
                    taint[int(root[6:])] = True
            tr: list[Any] = []

            def slot(i: int) -> Any:
                op = cops[i]
                k = op[0]
                if k in ("start", "doc", "claim", "deliver"):
                    return cfv[op[2]]
                if k == "get":
                    return tuple(NONE if not chain.get(kid) else cfv[chain[kid][-1]] for kid in op[2])
                if k == "pred":
                    pos, kids = op[2], op[3]
                    kk = consts[i]
                    rows = []
                    for kid in kids:
                        c = chain.get(kid)
                        if c:
                            v = cfv[c[-1]]
                            if v[0] != TOMB and all(v[p] == x for p, x in zip(pos, kk, strict=True)):
                                rows.append((kid, v))
                    return frozenset(rows)
                if k == "tool":
                    return tuple(cfv.get(r) for r in op[2])
                if op[2]:
                    return slot(i - 1)
                return tuple(cfv.get(r) for r in op[3])

            def leaf(d: int, nabs: int, om: int) -> None:
                if om & 1:
                    out["leaves_o"] += 1
                    out["Uo"] |= d
                    return
                if om & 2:
                    out["leaves_f"] += 1
                    out["Uf"] |= d
                    return
                out["leaves"] += 1
                out["U"] |= d
                if nabs == 0:
                    out["Uv"] |= d
                if trace and out["witness"] is None and d & ncm:
                    out["witness"] = (wi, list(tr))

            def after_input(i: int, d: int, nabs: int, om: int) -> None:
                t = cops[i][1]
                if not taint[t] and slot(i) != rslots[i]:
                    taint[t] = True
                    go(i + 1, d | tbit[t], nabs, om)
                    taint[t] = False
                else:
                    go(i + 1, d, nabs, om)

            def go(i: int, d: int, nabs: int, om: int) -> None:
                if i == n:
                    leaf(d, nabs, om)
                    return
                op = cops[i]
                k = op[0]
                t = op[1]
                if k in ("start", "doc", "claim", "deliver", "get", "pred", "tool", "toolerr"):
                    if absent[t]:
                        go(i + 1, d, nabs, om)
                        return
                    if omit and k == "get" and not om:
                        miss = [kid for kid in op[2] if not chain.get(kid) and not any(self._kid_of(x) == kid for x in self.ops[i][3])]
                        if miss and any(taint[u] and not absent[u] and u != t and self.first_op.get(u, n) < i for u in tasks):
                            for kid in miss:
                                chain[kid] = [f"version:o{i}k{kid}"]
                                cfv[f"version:o{i}k{kid}"] = (1,) * self.lay.cells_of(keys[kid][0])
                            after_input(i, d, nabs, om | 1)
                            for kid in miss:
                                del chain[kid]
                                del cfv[f"version:o{i}k{kid}"]
                    after_input(i, d, nabs, om)
                    return
                if k == "write":
                    _, _, kind, kid, vid, ref, b, tab = op
                    r = rv[ref]
                    if absent[t]:
                        cfv[ref] = None
                        go(i + 1, d | b, nabs, om)
                        cfv[ref] = r
                        return
                    top = chain.get(kid)
                    base = cfv[top[-1]] if top else None
                    if base is None or base[0] == TOMB:
                        base = (-1,) * self.lay.cells_of(tab)
                    isroot = ref == root
                    if kind != "create" and not top and not taint[t] and not isroot:
                        # A clean task updates or deletes a key that has no version in the
                        # counterfactual run. The store refuses (RB_NOT_FOUND), so the task sees
                        # an error input and writes nothing. That changes which keys a task
                        # outside the damage set finds present, which A10 excludes: the leaf is
                        # kept apart (Uf), outside the commission class.
                        taint[t] = True
                        cfv[ref] = None
                        go(i + 1, d | b | tbit[t], nabs, om | 2)
                        taint[t] = False
                        cfv[ref] = r
                        return
                    if isroot:
                        choices = [c for c in self._write_domain(kind, tab, base) if c != r]
                    elif taint[t]:
                        choices = self._write_domain(kind, tab, base)
                        if self.observed is not None and vid not in self.observed:
                            diff = next((c for c in choices if c is not None and c != r), None)
                            choices = [None] if diff is None else [diff, None]
                    elif kind == "delete":
                        choices = [(TOMB, *base)]
                    elif kind == "update":
                        choices = [tuple(x if o is None else o for x, o in zip(base, outs[vid], strict=True))]
                    else:
                        choices = [r]
                    for c in choices:
                        if c is not None:
                            chain.setdefault(kid, []).append(ref)
                        cfv[ref] = c
                        tr.append((ref, c))
                        absent_inc = c is None and not (isroot and kind == "delete")
                        go(i + 1, d | b if c != r else d, nabs + absent_inc, om)
                        tr.pop()
                        if c is not None:
                            chain[kid].pop()
                            if not chain[kid]:
                                del chain[kid]
                    cfv[ref] = r
                    return
                if k == "spawn":
                    ch, cb = op[2], op[3]
                    ref = f"task:T{ch}"
                    if ref == root:
                        go(i + 1, d, nabs, om)
                        return
                    old_abs, old_taint = absent[ch], taint[ch]
                    if absent[t]:
                        absent[ch] = True
                        go(i + 1, d | cb, nabs, om)
                    else:
                        for c in ([0, 1, None] if taint[t] else [0]):
                            if c is None:
                                absent[ch] = True
                            elif c != 0:
                                taint[ch] = True
                            tr.append((ref, c))
                            go(i + 1, d | cb if c != 0 else d, nabs + (c is None), om)
                            tr.pop()
                            absent[ch], taint[ch] = old_abs, old_taint
                    absent[ch], taint[ch] = old_abs, old_taint
                    return
                ref, b = op[2], op[3]  # send, effect
                if absent[t]:
                    cfv[ref] = None
                    go(i + 1, d | b, nabs, om)
                else:
                    isroot = ref == root
                    for c in [1, None] if isroot else (self._scalar(ref) if taint[t] else [0]):
                        cfv[ref] = c
                        tr.append((ref, c))
                        go(i + 1, d | b if c != 0 else d, nabs + (c is None and not isroot), om)
                        tr.pop()
                cfv[ref] = 0

            d0 = bit[root]
            if root.startswith(("document:", "config:", "queue_item:")):
                cfv[root] = 1
                go(0, d0, 0, 0)
            elif root.startswith("version:") and root[8:] in {v for v, _ in self.seeds}:
                kid = next(k for v, k in self.seeds if v == root[8:])
                real = rv[root]
                ncell = self.lay.cells_of(keys[kid][0])
                for c in [*product((0, 1), repeat=ncell), None]:
                    if c == real:
                        continue
                    cfv[root] = c
                    chain[kid] = [] if c is None else [root]
                    go(0, d0, int(c is None), 0)
                chain[kid] = [root]
                cfv[root] = real
            else:
                go(0, d0, 0, 0)
        return out
