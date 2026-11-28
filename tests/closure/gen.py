"""Random finance-shaped logs for the closure property tests, generated with their real run.

The skeleton and the real values are drawn together, so every logged predicate result is the one
the real values give and every reference points backwards in the log, as a store would produce.
Every update or delete reads its base version first, in the same task (tools.md section 8).

`GenOptions` switches on the log shapes for which closure_spec.md is unsound or not minimal. The
acceptance property tests run with all of them off; tests/closure/test_spec_gaps.py shows a
counterexample for each.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any

from .logbuilder import LogBuilder
from .model import K_VALUES, M_VALUES, SMALL, Pred, World


@dataclass(frozen=True)
class Table:
    k_field: str
    m_field: str
    mutable: tuple[str, ...]
    creates: bool
    rows: int
    deletes: bool = False
    immutable_queries: bool = False


TABLES: dict[str, Table] = {
    # Never created or deleted inside the log; queried on either field.
    "invoice": Table(
        "invoice_number",
        "status",
        ("status", "amount_minor", "period", "vendor_bank_account_id"),
        False,
        3,
        immutable_queries=True,
    ),
    # Created and updated, never deleted; queried on either field: the X11 class, where a tainted
    # create taints every later query on the table (rule R4(b), revision 2).
    "goods_receipt": Table(
        "gr_number", "status", ("status", "quantity"), True, 1, immutable_queries=True
    ),
    # Created, updated and deleted; queried on its mutable field only (see GenOptions).
    "purchase_order": Table("po_number", "status", ("status", "amount_minor"), True, 2, True),
    # Created, updated and deleted; read by key lookup only.
    "vendor": Table(
        "vendor_id", "bank_account_id", ("name", "address", "bank_account_id"), True, 2, True
    ),
}
QUERIED = ("invoice", "goods_receipt", "purchase_order")


@dataclass(frozen=True)
class GenOptions:
    max_events: int = 40
    max_tasks: int = 6
    immutable_predicates_anywhere: bool = False
    """Immutable-field predicates on a table whose rows are created or deleted (gap G2)."""
    mixed_predicates: bool = False
    """Predicates over a mutable and an immutable field at once (D00-09 over-taint, gap G7)."""
    preexisting_roots_anywhere: bool = False
    """Roots that are versions written before the log, in queried tables (vector X17)."""
    unlogged_base_reads: bool = False
    """Some updates and deletes do not log a read of their base (rule R3(c), vector X14)."""
    task_roots: bool = True
    """Some roots are `task:` references (rule R5(a), vector X13)."""


SOUNDNESS = GenOptions(
    immutable_predicates_anywhere=True,
    mixed_predicates=True,
    preexisting_roots_anywhere=True,
    unlogged_base_reads=True,
)
"""Every shape the commission-fault class admits (assumption A10). Soundness must hold on all of
them. The only shape left out is an omission, which no log-only closure can see (A10)."""
MINIMALITY = GenOptions()
"""The shapes where a witness can be built from the world's own predicate constants and values.
Mixed predicates (X16), immutable-field queries on tables with deletes, and unlogged base reads
make some members minimal only at the granularity of the view (closure_spec.md section 1), where
the witness would also choose constants and values; those are left to the theory."""


ACTIONS = (
    ("read", 3),
    ("doc", 1),
    ("claim", 2),
    ("query", 3),
    ("tool", 1),
    ("update", 3),
    ("delete", 1),
    ("create", 2),
    ("send", 2),
    ("effect", 1),
    ("spawn", 1),
)


class _Gen:
    def __init__(self, rng: random.Random, opts: GenOptions) -> None:
        self.rng, self.opts = rng, opts
        self.b = LogBuilder()
        self.w = World(events=self.b.events)
        self.values: dict[str, Any] = {}
        self.live: dict[str, str] = {}
        self.deleted: set[str] = set()
        self.write_seq: dict[str, int] = {}
        self.tasks: list[str] = []
        self.started: set[str] = set()
        self.n = 0
        self.unclaimed: list[str] = []
        self.last_sent: dict[str, str] = {}
        self.produced: list[str] = []
        self.inputs_seen: set[str] = set()
        for table, shape in TABLES.items():
            self.w.table_keys[table] = []
            for i in range(1, shape.rows + 1):
                key = f"{table}:{table[:3].upper()}{i}"
                version = f"version:v_{table[:3]}{i}_0"
                self._initial(version, (rng.choice(K_VALUES), rng.choice(M_VALUES)))
                self.w.table_keys[table].append(key)
                self.w.preexisting[key] = version
                self.w.key_of_version[version] = key
                self.live[key] = version
        for ref in ("document:d1", "document:d2", "config:cfg_a", "config:cfg_b"):
            self._initial(ref, rng.choice(SMALL))

    def _initial(self, ref: str, value: Any) -> None:
        self.w.initial[ref] = value
        self.values[ref] = value

    def _id(self, prefix: str) -> str:
        self.n += 1
        return f"{prefix}{self.n}"

    def _output(self, seq: int, ref: str, value: Any) -> None:
        self.w.real_out[seq] = value
        self.values[ref] = value
        self.produced.append(ref)

    # --- tasks ----------------------------------------------------------------------------------

    def pick_task(self) -> str:
        if not self.tasks or (len(self.tasks) < self.opts.max_tasks and self.rng.random() < 0.3):
            task = self._id("t")
            self.tasks.append(task)
            if self.rng.random() < 0.5:
                config = self.rng.choice(("cfg_a", "cfg_b"))
                self.b.task_start(task, config)
                self.inputs_seen.add("config:" + config)
            self.started.add(task)
            return task
        return self.rng.choice(self.tasks)

    # --- actions --------------------------------------------------------------------------------

    def act(self, task: str, action: str) -> None:
        getattr(self, "a_" + action)(task)

    def a_read(self, task: str) -> None:
        key = self.rng.choice(sorted(self.live))
        self.b.read(task, [self.live[key]], [key])
        self.inputs_seen.add(self.live[key])

    def a_doc(self, task: str) -> None:
        doc = self.rng.choice(("document:d1", "document:d2"))
        self.b.doc_get(task, [doc])
        self.inputs_seen.add(doc)

    def a_claim(self, task: str) -> None:
        if self.unclaimed:
            message = self.unclaimed.pop(self.rng.randrange(len(self.unclaimed)))
            self.b.claim(task, message, queue="q_main")
            self.b.deliver(task, message)
            return
        item = "queue_item:" + self._id("qi")
        self._initial(item, self.rng.choice(SMALL))
        self.b.claim(task, item, queue="q_items")
        self.inputs_seen.add(item)

    def a_query(self, task: str) -> None:
        table = self.rng.choice(QUERIED)
        shape = TABLES[table]
        fields = ["m"]
        if shape.immutable_queries or self.opts.immutable_predicates_anywhere:
            fields = self.rng.choice((["m"], ["k"]))
        if self.opts.mixed_predicates and self.rng.random() < 0.5:
            fields = ["m", "k"]
        pred = Pred(table, tuple((f, self.rng.choice(K_VALUES)) for f in fields))
        results = sorted(
            self.live[key]
            for key in self.w.table_keys[table]
            if pred.holds(self.values.get(self.live[key]))
        )
        names = [shape.m_field if f == "m" else shape.k_field for f in fields]
        seq = self.b.query(task, table, names, results, mutable=list(shape.mutable))
        self.w.preds[seq] = pred

    def a_tool(self, task: str) -> None:
        objects = set(self.produced) | self.inputs_seen | set(self.live.values())
        pool = sorted(ref for ref in objects if not ref.startswith("task:"))  # gap G9
        refs = self.rng.sample(pool, k=min(len(pool), self.rng.randint(1, 2)))
        call = self._id("c")
        self.b.tool_call(task, call)
        self.b.tool_result(task, call, refs)

    def _write(self, task: str, key: str, op: str, value: Any) -> None:
        base = None if op == "create" else self.live[key]
        logged = not (self.opts.unlogged_base_reads and self.rng.random() < 0.3)
        if base is not None and logged:
            self.b.read(task, [base], [key])
        version = "version:" + self._id("v")
        seq = self.b.write(task, version, key, op=op, base=base)
        self._output(seq, version, value)
        self.w.writes_of_key.setdefault(key, []).append((seq, version))
        self.w.key_of_version[version] = key
        self.write_seq[version] = seq
        self.live[key] = version
        if op == "delete":
            self.deleted.add(key)

    def _alive(self, deletable_only: bool) -> list[str]:
        return [
            key
            for key in sorted(self.live)
            if key not in self.deleted and (TABLES[key.split(":")[0]].deletes or not deletable_only)
        ]

    def a_update(self, task: str) -> None:
        keys = self._alive(False)
        if keys:
            key = self.rng.choice(keys)
            k = self.values[self.live[key]][0]
            self._write(task, key, "update", (k, self.rng.choice(M_VALUES)))

    def a_delete(self, task: str) -> None:
        keys = self._alive(True)
        if keys:
            self._write(task, self.rng.choice(keys), "delete", None)

    def a_create(self, task: str) -> None:
        table = self.rng.choice(("goods_receipt", "purchase_order", "vendor"))
        key = f"{table}:{table[:3].upper()}{self._id('n')}"
        self.w.table_keys[table].append(key)
        value = (self.rng.choice(K_VALUES), self.rng.choice(M_VALUES))
        self._write(task, key, "create", value)

    def a_send(self, task: str) -> None:
        message = "message:" + self._id("m")
        seq = self.b.send(task, message)
        self._output(seq, message, self.rng.choice(SMALL))
        self.unclaimed.append(message)
        self.last_sent[task] = message

    def a_effect(self, task: str) -> None:
        effect = "effect:" + self._id("e")
        seq = self.b.effect(task, effect)
        self._output(seq, effect, self.rng.choice(SMALL))

    def a_spawn(self, task: str) -> None:
        if len(self.tasks) >= self.opts.max_tasks:
            return
        child = self._id("t")
        seq = self.b.spawn(task, child, from_message=self.last_sent.get(task))
        self._output(seq, "task:" + child, self.rng.choice(SMALL))
        self.tasks.append(child)

    # --- roots ----------------------------------------------------------------------------------

    def choose_roots(self) -> None:
        candidates = set(self.produced) - {r for r in self.produced if r.startswith("task:")}
        candidates |= {r for r in self.inputs_seen if not r.startswith("version:")}
        for key, version in self.w.preexisting.items():
            if key.startswith("vendor:") or self.opts.preexisting_roots_anywhere:
                candidates.add(version)
        pool = sorted(candidates) or ["document:d1"]
        roots = self.rng.sample(pool, k=min(len(pool), self.rng.randint(1, 2)))
        self.w.clean = {root: self.clean_value(root) for root in roots}
        if self.opts.task_roots and self.tasks and self.rng.random() < 0.25:
            task_root = "task:" + self.rng.choice(self.tasks)
            roots.append(task_root)
            self.w.root_tasks = frozenset({task_root})
        self.w.roots = tuple(sorted(set(roots)))

    def clean_value(self, root: str) -> Any:
        """A value for the root in the clean run, different from its real value. A seeded row
        is a create in the version table, so its clean value may differ in every field."""
        real = self.values[root]
        if not root.startswith("version:"):
            return real + 10
        if root in self.write_seq:
            payload = self.b.events[self.write_seq[root] - 1]["payload"]
            base = self.values.get(payload["base_version"]) if payload["base_version"] else None
            domain = self.w.base_value_domain(payload["op"], base)
        else:
            domain = self.w.base_value_domain("create", None)
        options = [value for value in domain if value != real]
        return self.rng.choice(options)


def generate(rng: random.Random, opts: GenOptions | None = None) -> World:
    """One world: a log, its real run, roots and their clean values."""
    gen = _Gen(rng, opts or GenOptions())
    if rng.random() < 0.5:
        gen.b.config_change("cfg_b")
    target = rng.randint(4, gen.opts.max_events)
    names = [name for name, _ in ACTIONS]
    weights = [weight for _, weight in ACTIONS]
    while len(gen.b.events) < target:
        gen.act(gen.pick_task(), rng.choices(names, weights)[0])
    gen.choose_roots()
    gen.w.write_seq = dict(gen.write_seq)
    return gen.w
