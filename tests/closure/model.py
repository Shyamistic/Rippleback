"""A brute-force model of black-box agents over a fixed log skeleton, for Theorem 1 tests.

A `World` is a log L (event bodies) plus the values of the real run that produced it. A run
re-executes the same skeleton (the same events, the same versions named by key lookups, the same
claims and spawns) and computes a value for every output from the values of the task's inputs
logged before it. What may change between runs is values, including a record's existence (a
write may delete in one run and update in the other) and which rows a predicate read returns.

Record values are `None` (absent: deleted, or never created) or a pair `(k, m)`: `k` is the
table's immutable field (set at create, copied from the base on update), `m` its mutable field.
The store rejects an update or delete of an absent row, so such a write leaves the row absent.

A policy is an agent function: given an output event and the task's input history in this run it
returns the output's value. Every policy here returns the real value whenever the inputs it
depends on equal the real ones, so it is consistent with L (L constrains the function only on
inputs that occurred). That is exactly the quantifier of Theorem 1.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Protocol

FRESH = 9
"""A mutable-field value no predicate constant equals, used by maximally sensitive witnesses."""
K_VALUES = (0, 1)
M_VALUES = (0, 1)
SMALL = (0, 1, 2, 3)
"""Value domain of messages, effects and spawn requests."""


def h(*parts: object) -> int:
    """A deterministic hash (Python's own hash of str is salted per process)."""
    return int.from_bytes(hashlib.blake2b(repr(parts).encode(), digest_size=8).digest(), "big")


@dataclass(frozen=True)
class Pred:
    """An equality predicate: every `(field, const)` clause must hold; field is "k" or "m"."""

    table: str
    clauses: tuple[tuple[str, int], ...]

    def holds(self, value: Any) -> bool:
        if value is None:
            return False
        return all(value[0 if f == "k" else 1] == c for f, c in self.clauses)


@dataclass
class World:
    events: list[dict[str, Any]]
    initial: dict[str, Any] = field(default_factory=dict)
    real_out: dict[int, Any] = field(default_factory=dict)
    preds: dict[int, Pred] = field(default_factory=dict)
    table_keys: dict[str, list[str]] = field(default_factory=dict)
    preexisting: dict[str, str] = field(default_factory=dict)
    writes_of_key: dict[str, list[tuple[int, str]]] = field(default_factory=dict)
    key_of_version: dict[str, str] = field(default_factory=dict)
    write_seq: dict[str, int] = field(default_factory=dict)
    roots: tuple[str, ...] = ()
    clean: dict[str, Any] = field(default_factory=dict)
    root_tasks: frozenset[str] = frozenset()
    """Task roots (rule R5(a)): `task:` references whose function is replaced in the clean run."""

    def version_table(self) -> list[dict[str, Any]]:
        """The version table of the view: seeded rows, created before the log."""
        return [
            {
                "version_id": version,
                "record_key": key,
                "table": key.split(":", 1)[0],
                "op": "create",
                "writer_event_seq": None,
            }
            for key, version in sorted(self.preexisting.items())
        ]

    def origin(self, record_key: str) -> str | None:
        """The version that brought the row into existence: its seeded version or its create."""
        if record_key in self.preexisting:
            return self.preexisting[record_key]
        writes = self.writes_of_key.get(record_key, [])
        return writes[0][1] if writes else None

    def live_version(self, record_key: str, before_seq: int) -> str | None:
        """The version of `record_key` live just before `before_seq` (structural)."""
        live = self.preexisting.get(record_key)
        for seq, version in self.writes_of_key.get(record_key, []):
            if seq < before_seq:
                live = version
        return live

    def base_value_domain(self, op: str, base: Any) -> list[Any]:
        """Values a write may take in a counterfactual run, given its base's value there."""
        if op == "create":
            return [None] + [(k, m) for k in K_VALUES for m in M_VALUES]
        if base is None:
            return [None]
        return [None] + [(base[0], m) for m in M_VALUES]


class Policy(Protocol):
    def output(
        self, event: dict[str, Any], history: list[Any], base: Any, real: Run | None
    ) -> Any: ...

    def deviate(self, event: dict[str, Any], base: Any) -> Any: ...


@dataclass
class Run:
    values: dict[str, Any]
    history: dict[str, list[Any]]
    out: dict[int, Any]
    inputs: dict[int, Any]


class RealPolicy:
    def __init__(self, world: World) -> None:
        self.world = world

    def output(self, event: dict[str, Any], history: list[Any], base: Any, real: Run | None) -> Any:
        return self.world.real_out[event["seq"]]

    def deviate(self, event: dict[str, Any], base: Any) -> Any:
        return fresh(self.world, event, base)


def evaluate(world: World, pred: Pred, live: dict[str, str], values: dict[str, Any]) -> Any:
    rows = []
    for key in world.table_keys.get(pred.table, []):
        version = live.get(key)
        if version is not None and pred.holds(values.get(version)):
            rows.append((version, values[version]))
    return tuple(sorted(rows))


def simulate(
    world: World,
    policy: Policy,
    roots: dict[str, Any],
    real: Run | None = None,
    root_tasks: frozenset[str] = frozenset(),
) -> Run:
    """Run the skeleton once. `roots` maps each root to its value in this run; a task in
    `root_tasks` has its function replaced, so every output takes a value no real input gives."""
    values: dict[str, Any] = dict(world.initial)
    values.update({ref: v for ref, v in roots.items() if ref in world.initial})
    live: dict[str, str] = dict(world.preexisting)
    history: dict[str, list[Any]] = defaultdict(list)
    out: dict[int, Any] = {}
    inputs: dict[int, Any] = {}
    for e in world.events:
        kind, p, task, seq = e["kind"], e["payload"], e["task_id"], e["seq"]
        if kind == "task_start":
            history[task].append(("cfg", values.get("config:" + p["config_version"])))
        elif kind == "read":
            if p["primitive"] == "queue_claim":
                history[task].append(("claim", values.get(p["claimed"])))
            else:
                refs = list(p.get("documents", [])) + list(p["versions"])
                history[task].append(("read", tuple(values.get(r) for r in refs)))
        elif kind == "msg_deliver":
            history[task].append(("deliver", values.get(p["message"])))
        elif kind == "tool_result":
            history[task].append(("tool", tuple(values.get(r) for r in p["derived_from"])))
        elif kind == "predicate_read":
            history[task].append(("query", evaluate(world, world.preds[seq], live, values)))
        elif kind in ("write", "msg_send", "effect_submit", "spawn"):
            product = _product(e)
            base = values.get(p["base_version"]) if kind == "write" and p["base_version"] else None
            if product in roots:
                value = roots[product]
            elif "task:" + task in root_tasks:
                value = policy.deviate(e, base)
            else:
                value = policy.output(e, list(history[task]), base, real)
            if kind == "write" and p["op"] != "create":
                if base is None:
                    value = None  # the store rejects a write to an absent row
                elif value is not None:
                    value = (base[0], value[1])  # an update keeps its base's immutable field
            out[seq] = value
            values[product] = value
            if kind == "write":
                live[p["record_key"]] = product
            if kind == "spawn":
                history[product.split(":", 1)[1]] = [("spawn", value)]
            continue
        else:
            continue
        inputs[seq] = history[task][-1]
    return Run(values=values, history=dict(history), out=out, inputs=inputs)


_PRODUCT_FIELD = {
    "write": "version",
    "msg_send": "message",
    "effect_submit": "effect",
    "spawn": "child_task",
}


def _product(e: dict[str, Any]) -> str:
    product: str = e["payload"][_PRODUCT_FIELD[e["kind"]]]
    return product


def difference(real: Run, other: Run) -> set[str]:
    """Objects whose value differs, and tasks whose input history differs."""
    diff = {
        ref
        for ref in set(real.values) | set(other.values)
        if real.values.get(ref) != other.values.get(ref)
    }
    for task in set(real.history) | set(other.history):
        if real.history.get(task, []) != other.history.get(task, []):
            diff.add("task:" + task)
    return diff


class RandomPolicy:
    """A random black-box function per output: constant with probability 1/5, otherwise a hash
    of a random subset of the task's earlier inputs, mapped into the output's value domain."""

    def __init__(self, world: World, seed: int) -> None:
        self.world = world
        self.seed = seed

    def output(self, event: dict[str, Any], history: list[Any], base: Any, real: Run | None) -> Any:
        seq = event["seq"]
        real_value = self.world.real_out[seq]
        if real is None or h(self.seed, seq, "mode") % 5 == 0:
            return real_value
        real_history = real.history.get(event["task_id"], [])[: len(history)]
        subset = [j for j in range(len(history)) if h(self.seed, seq, j) % 10 < 7]
        seen = tuple(history[j] for j in subset)
        if seen == tuple(real_history[j] for j in subset):
            return real_value
        return self._pick(event, base, seen)

    def deviate(self, event: dict[str, Any], base: Any) -> Any:
        """The output of a task root: its function is replaced, so any value of the domain."""
        return self._pick(event, base, "root")

    def _pick(self, event: dict[str, Any], base: Any, salt: object) -> Any:
        if event["kind"] == "write":
            domain = self.world.base_value_domain(event["payload"]["op"], base)
        else:
            domain = list(SMALL)
        return domain[h(self.seed, event["seq"], salt) % len(domain)]


class WitnessPolicy:
    """Maximally sensitive: any change in a task's earlier inputs changes the output, to a value
    no real input gives (`targeted` overrides it for chosen writes)."""

    def __init__(self, world: World, targeted: dict[int, Any]) -> None:
        self.world = world
        self.targeted = targeted

    def output(self, event: dict[str, Any], history: list[Any], base: Any, real: Run | None) -> Any:
        seq = event["seq"]
        assert real is not None
        if history == real.history.get(event["task_id"], [])[: len(history)]:
            return self.world.real_out[seq]
        if seq in self.targeted:
            return self.targeted[seq]
        return fresh(self.world, event, base)

    def deviate(self, event: dict[str, Any], base: Any) -> Any:
        """A task root's output: the targeted value if the witness chose one, else fresh."""
        return self.targeted.get(event["seq"], fresh(self.world, event, base))


def fresh(world: World, event: dict[str, Any], base: Any) -> Any:
    """A value different from the real one that matches no predicate constant."""
    if event["kind"] != "write":
        return ("fresh", event["seq"])
    real_value = world.real_out[event["seq"]]
    if event["payload"]["op"] == "create":
        return (real_value[0] if real_value is not None else 0, FRESH)
    return None if base is None else (base[0], FRESH)
