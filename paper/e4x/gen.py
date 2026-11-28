"""Exhaustive generator of well-formed gateway logs for E4-X (work item X12b).

A log is a sequence of *ops*. An op is one gateway event, except that a message claim is two
(``queue_claim`` read, then ``msg_deliver``) and a lookup that misses is two (the ``read``, then the
``RB_NOT_FOUND`` error ``tool_result``), as tools.md sections 3, 4.1 and 5.1 emit them. The
generator simulates the store while it builds the log, so every log obeys the store semantics by
construction:

* a read returns the live version of each key at that position (the tombstone for a deleted key,
  nothing for a key that never existed); no op names a version written later (D00-56);
* ``update`` and ``delete`` take the live version as base, ``create`` has none, a deleted key stays
  deleted (tombstones are versions, never row removal);
* ``queue.claim`` is first in first out: seeded items first, then messages in send order;
* a ``predicate_read`` lists exactly the rows whose live version matches the predicate for some
  assignment of field values and constants (``realizable``).

Which table a key lives in is part of the log only where an event shows it: a ``write`` names its
table and a ``predicate_read`` result names rows of its table. The generator therefore fixes a
key's table at that first observation, so two logs are never the same event sequence.

Symmetry reduction (``canon=True``). A task, key, table, field, document or configuration that is
new at an op must carry the lowest unused id (renaming by first appearance). Version, message,
effect and queue-item ids come from counters and are canonical already. With ``canon=False`` any
unused id may be chosen, the unreduced universe that tests compare against.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from itertools import combinations, combinations_with_replacement, product
from typing import Any

import worlds


@dataclass(frozen=True)
class Bound:
    name: str
    events: int  # events per log, task_start included
    tasks: int
    keys: int
    tables: int
    fields: int  # distinct predicate fields per table
    docs: int
    cfgs: int
    preds: int  # predicate reads per log
    pred_new: int  # fresh seeded rows a predicate result may reveal
    tool_max: int  # derived_from size of a third-party tool result
    seeded_q: int  # seeded queue items
    msgs: int = 3
    effs: int = 2
    many: bool = True  # store.get_many (two keys in one read)
    protos: tuple[str, ...] = ("mcp_msg", "a2a")
    starts: bool = True  # a task may open with a task_start
    spawn: bool = True
    conflict: bool = True


class St:
    """One log under construction plus the store state needed to extend it."""

    __slots__ = (
        "ops",
        "nev",
        "tasks",
        "cfgs",
        "docs",
        "keys",
        "tabs",
        "nver",
        "msgs",
        "neff",
        "qseed",
        "mclaimed",
        "seeds",
        "npred",
    )

    def __init__(self) -> None:
        self.ops: tuple[tuple[Any, ...], ...] = ()
        self.nev = 0
        self.tasks: dict[int, tuple[int, bool]] = {}  # task -> (events so far, has task_start)
        self.cfgs: frozenset[int] = frozenset()
        self.docs: frozenset[int] = frozenset()
        # kid -> (table or None, state 'l' live | 'u' never written | 'd' deleted, versions)
        self.keys: dict[int, tuple[int | None, str, tuple[str, ...]]] = {}
        self.tabs: dict[int, tuple[tuple[int, str], ...]] = {}  # table -> ((fid, 'm'|'i'), ...)
        self.nver = 0
        self.msgs: tuple[tuple[str, bool], ...] = ()  # (protocol, taken)
        self.neff = 0
        self.qseed = 0
        self.mclaimed = False
        self.seeds: tuple[tuple[str, int], ...] = ()  # (seed version, kid)
        self.npred = 0

    def clone(self) -> St:
        c = St.__new__(St)
        c.ops, c.nev, c.cfgs, c.docs = self.ops, self.nev, self.cfgs, self.docs
        c.tasks, c.keys, c.tabs = dict(self.tasks), dict(self.keys), dict(self.tabs)
        c.nver, c.msgs, c.neff, c.qseed = self.nver, self.msgs, self.neff, self.qseed
        c.mclaimed, c.seeds, c.npred = self.mclaimed, self.seeds, self.npred
        return c


def fresh(used: Any, cap: int, canon: bool) -> list[int]:
    """Ids a new task, key, table, field, doc or config may take."""
    if canon:
        return [len(used)] if len(used) < cap else []
    return [i for i in range(cap) if i not in used]


def _fresh_sets(used: Any, cap: int, n: int, canon: bool) -> Iterator[tuple[int, ...]]:
    if n == 0:
        yield ()
    elif canon:
        if len(used) + n <= cap:
            yield tuple(range(len(used), len(used) + n))
    else:
        yield from combinations([i for i in range(cap) if i not in used], n)


def _push(c: St, t: int, ops: list[tuple[Any, ...]], start: bool = False) -> St:
    c.ops = c.ops + tuple(ops)
    c.nev += len(ops)
    n, s = c.tasks.get(t, (0, False))
    c.tasks[t] = (n + len(ops), s or start)
    return c


def _vid(c: St) -> str:
    c.nver += 1
    return f"v{c.nver}"


def _table_ids(st: St) -> set[int]:
    ids = set(st.tabs)
    ids.update(k[0] for k in st.keys.values() if k[0] is not None)
    return ids


def _introduce(c: St, kid: int, seeded: bool) -> None:
    """A key new to the log: seeded (live before the view, with a seed version) or unborn."""
    if seeded:
        vid = _vid(c)
        c.keys[kid] = (None, "l", (vid,))
        c.seeds = c.seeds + ((vid, kid),)
    else:
        c.keys[kid] = (None, "u", ())


def _set_table(c: St, kid: int, tab: int) -> bool:
    """Fix the table of a key at its first observation; True when an earlier predicate read on
    that table must be re-checked (the key was live then and did not match)."""
    old = c.keys[kid]
    c.keys[kid] = (tab, old[1], old[2])
    c.tabs.setdefault(tab, ())
    return old[0] is None and c.npred > 0


def children(st: St, B: Bound, canon: bool = True) -> Iterator[St]:
    """Every log that is one tool call longer than `st`, in a fixed order."""
    room = B.events - st.nev
    if room <= 0:
        return
    for t in sorted(st.tasks) + fresh(st.tasks, B.tasks, canon):
        yield from _moves(st, B, canon, t, room)


def _key_entries(st: St, B: Bound, canon: bool) -> list[tuple[int, str | None]]:
    """Keys a read may name: existing ones, or a new key, seeded ('l') or unborn ('u')."""
    out: list[tuple[int, str | None]] = [(k, None) for k in sorted(st.keys)]
    for kid in fresh(st.keys, B.keys, canon):
        out.append((kid, "l"))
        out.append((kid, "u"))
    return out


def _moves(st: St, B: Bound, canon: bool, t: int, room: int) -> Iterator[St]:
    first = t not in st.tasks or st.tasks[t][0] == 0
    if first and B.starts:
        for cfg in sorted(st.cfgs) + fresh(st.cfgs, B.cfgs, canon):
            c = _push(st.clone(), t, [("start", t, cfg)], start=True)
            c.cfgs = c.cfgs | {cfg}
            yield c
    ents = _key_entries(st, B, canon)
    for kid, new in ents:  # store.get, one key
        c = st.clone()
        if new is not None:
            _introduce(c, kid, new == "l")
        _, state, vers = c.keys[kid]
        if state == "l":
            yield _push(c, t, [("get", t, (kid,), (vers[-1],))])
        elif room >= 2:
            seen = (vers[-1],) if state == "d" else ()
            yield _push(
                c, t, [("get", t, (kid,), seen), ("toolerr", t, "RB_NOT_FOUND", seen)]
            )
    if B.many:  # store.get_many, two keys, at most one of them new
        for (k1, n1), (k2, n2) in combinations(ents, 2):
            if k1 == k2 or (n1 is not None and n2 is not None):
                continue
            c = st.clone()
            for kid, new in ((k1, n1), (k2, n2)):
                if new is not None:
                    _introduce(c, kid, new == "l")
            ks = tuple(sorted((k1, k2)))
            vs = tuple(c.keys[k][2][-1] for k in ks if c.keys[k][2])
            yield _push(c, t, [("get", t, ks, vs)])
    for d in sorted(st.docs) + fresh(st.docs, B.docs, canon):  # doc.get
        c = _push(st.clone(), t, [("doc", t, d)])
        c.docs = c.docs | {d}
        yield c
    if not st.mclaimed and st.qseed < B.seeded_q:  # queue.claim of a seeded item
        c = _push(st.clone(), t, [("claim", t, f"queue_item:q{st.qseed}", None)])
        c.qseed += 1
        yield c
    head = next((i for i, m in enumerate(st.msgs) if m[0] == "mcp_msg" and not m[1]), None)
    if head is not None and room >= 2:  # queue.claim of the oldest message, then its delivery
        c = _push(st.clone(), t, [("claim", t, f"message:m{head + 1}", head + 1)])
        c = _push(c, t, [("deliver", t, head + 1)])
        c.mclaimed = True
        c.msgs = _take(c.msgs, head)
        yield c
    for i, m in enumerate(st.msgs):  # a2a delivery
        if m[0] == "a2a" and not m[1]:
            c = _push(st.clone(), t, [("deliver", t, i + 1)])
            c.msgs = _take(c.msgs, i)
            yield c
    yield from _preds(st, B, canon, t)
    yield from _tools(st, B, canon, t)
    yield from _writes(st, B, canon, t, ents)
    if len(st.msgs) < B.msgs:
        for proto in B.protos:
            c = _push(st.clone(), t, [("send", t, len(st.msgs) + 1, proto)])
            c.msgs = c.msgs + ((proto, False),)
            yield c
    if st.neff < B.effs:
        c = _push(st.clone(), t, [("effect", t, st.neff + 1)])
        c.neff += 1
        yield c
    if B.spawn:
        for child in fresh({*st.tasks, t}, B.tasks, canon):
            for fm in (None, *range(1, len(st.msgs) + 1)):
                c = _push(st.clone(), t, [("spawn", t, child, fm)])
                c.tasks[child] = (0, False)
                yield c


def _take(msgs: tuple[tuple[str, bool], ...], i: int) -> tuple[tuple[str, bool], ...]:
    return msgs[:i] + ((msgs[i][0], True),) + msgs[i + 1 :]


def _tables_for(st: St, B: Bound, canon: bool) -> list[int]:
    ids = _table_ids(st)
    return sorted(ids) + fresh(ids, B.tables, canon)


def _writes(
    st: St, B: Bound, canon: bool, t: int, ents: list[tuple[int, str | None]]
) -> Iterator[St]:
    for kid, new in ents:
        old = st.keys.get(kid)
        state = old[1] if old else None
        if new == "u" or state == "u":  # create: a new key, or one a missed lookup named
            for tab in _tables_for(st, B, canon):
                c = st.clone()
                if new is not None:
                    _introduce(c, kid, False)
                recheck = _set_table(c, kid, tab)
                vid = _vid(c)
                c.keys[kid] = (tab, "l", (vid,))
                _push(c, t, [("write", t, "create", kid, vid, None)])
                if not recheck or realizable(c):
                    yield c
        if new == "l" or state == "l":  # update or delete on the live version
            for op in ("update", "delete"):
                for tab in [old[0]] if old and old[0] is not None else _tables_for(st, B, canon):
                    c = st.clone()
                    if new is not None:
                        _introduce(c, kid, True)
                    recheck = _set_table(c, kid, tab) if c.keys[kid][0] is None else False
                    _, _, vers = c.keys[kid]
                    vid = _vid(c)
                    c.keys[kid] = (tab, "l" if op == "update" else "d", vers + (vid,))
                    _push(c, t, [("write", t, op, kid, vid, vers[-1])])
                    if not recheck or realizable(c):
                        yield c
            if B.conflict and old and len(old[2]) >= 2:
                yield _push(st.clone(), t, [("toolerr", t, "RB_CONFLICT", (old[2][-1],))])


def _tools(st: St, B: Bound, canon: bool, t: int) -> Iterator[St]:
    pool = [f"document:D{d}" for d in sorted(st.docs)]
    pool += [f"version:{v}" for k in sorted(st.keys) for v in st.keys[k][2]]
    new_docs = [f"document:D{d}" for d in fresh(st.docs, B.docs, canon)]
    for n in range(B.tool_max + 1):
        for combo in combinations(pool, n):
            yield _push(st.clone(), t, [("tool", t, combo)])
        if n:
            for combo in combinations(pool, n - 1):
                for nd in new_docs:
                    c = _push(st.clone(), t, [("tool", t, (*combo, nd))])
                    c.docs = c.docs | {int(nd.split(":D")[1])}
                    yield c


def _preds(st: St, B: Bound, canon: bool, t: int) -> Iterator[St]:
    if st.npred >= B.preds:
        return
    for tab in _tables_for(st, B, canon):
        fields = dict(st.tabs.get(tab, ()))
        det = [k for k in sorted(st.keys) if st.keys[k][0] == tab and st.keys[k][1] == "l"]
        und = [k for k in sorted(st.keys) if st.keys[k][0] is None and st.keys[k][1] == "l"]
        for n_new in range(0, B.fields - len(fields) + 1):
            for fids in _fresh_sets(fields, B.fields, n_new, canon):
                classes = (
                    combinations_with_replacement("im", n_new)
                    if canon
                    else product("im", repeat=n_new)
                )
                for cls in classes:
                    newf = tuple(zip(fids, cls, strict=True))
                    allf = sorted(set(fields) | set(fids))
                    for r in range(len(allf) + 1):
                        for S in combinations(allf, r):
                            if not set(fids) <= set(S):
                                continue  # a field is introduced by naming it in a predicate
                            yield from _pred_results(st, B, canon, t, tab, S, newf, det, und)


def _pred_results(
    st: St,
    B: Bound,
    canon: bool,
    t: int,
    tab: int,
    S: tuple[int, ...],
    newf: tuple[tuple[int, str], ...],
    det: list[int],
    und: list[int],
) -> Iterator[St]:
    for nrows in range(0, min(B.pred_new, B.keys - len(st.keys)) + 1):
        for newkeys in _fresh_sets(st.keys, B.keys, nrows, canon):
            free = und if S else und
            must = det if not S else []
            optional = (det if S else []) + free
            for r in range(len(optional) + 1):
                for sub in combinations(optional, r):
                    chosen = sorted(set(must) | set(sub) | set(newkeys))
                    c = st.clone()
                    if newf:
                        c.tabs[tab] = tuple(sorted(tuple(c.tabs.get(tab, ())) + newf))
                    c.tabs.setdefault(tab, ())
                    for kid in newkeys:
                        _introduce(c, kid, True)
                    recheck = False
                    for kid in chosen:
                        if c.keys[kid][0] is None:
                            recheck = _set_table(c, kid, tab) or recheck
                    res = tuple(c.keys[k][2][-1] for k in chosen)
                    c.npred += 1
                    _push(c, t, [("pred", t, tab, S, res)])
                    if (c.npred > 1 or nrows or recheck) and not realizable(c):
                        continue
                    yield c


def realizable(st: St) -> bool:
    """True when some assignment of field values and predicate constants explains every
    predicate result in the log (the store would have returned exactly these rows)."""
    return worlds.first_world(st.ops, st.keys, st.tabs, st.seeds) is not None


def node_at(path: tuple[int, ...], B: Bound, canon: bool = True) -> St:
    st = St()
    for i in path:
        st = list(children(st, B, canon))[i]
    return st


def walk(st: St, B: Bound, canon: bool = True) -> Iterator[St]:
    """Depth-first over `st` and every extension of it within the bound; every node is a log."""
    if st.nev:
        yield st
    for ch in children(st, B, canon):
        yield from walk(ch, B, canon)


def shallow(B: Bound, depth: int, canon: bool = True) -> Iterator[St]:
    """Logs of fewer than `depth` moves: the ones no unit of `units` covers."""

    def go(st: St, d: int) -> Iterator[St]:
        if st.nev and d < depth:
            yield st
        if d < depth - 1:
            for ch in children(st, B, canon):
                yield from go(ch, d + 1)

    yield from go(St(), 0)


def units(B: Bound, depth: int, canon: bool = True) -> list[tuple[int, ...]]:
    """Paths of `depth` moves; every log of at least `depth` moves lies under exactly one.
    Shorter logs are the `()` unit's own."""
    out: list[tuple[int, ...]] = []

    def go(st: St, path: tuple[int, ...]) -> None:
        if len(path) == depth:
            out.append(path)
            return
        for i, ch in enumerate(children(st, B, canon)):
            go(ch, (*path, i))

    go(St(), ())
    return out
