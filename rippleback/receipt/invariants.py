"""Evaluate the declarative invariants of bundle.md section 7.2 on a post-repair state.

The state is the row model of the contract: for each record key the live version, a row of its
table unless it is a tombstone. This is Rippleback's own evaluator; `rb-verify` has an independent
one and the two must agree (check 7), which `invariant_vectors.json` pins.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

Rows = Mapping[str, Sequence[Mapping[str, Any]]]
ORDER = {
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
}


def _integer(value: object) -> bool:
    return (isinstance(value, int) and not isinstance(value, bool)) or (
        isinstance(value, float) and value == int(value)
    )


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _scalar(value: object) -> bool:
    return not isinstance(value, (dict, list))


def _pairs(definition: Mapping[str, Any]) -> list[tuple[str, str]]:
    return [(p[0].split(".", 1)[1], p[1].split(".", 1)[1]) for p in definition["join"]]


def _joined(definition: Mapping[str, Any], rows: Rows, *, bound: bool) -> bool:
    left, right = definition["left"], definition["right"]
    pairs = _pairs(definition)
    for lrow in rows.get(left["table"], ()):
        for rrow in rows.get(right["table"], ()):
            if not all(lrow.get(a) == rrow.get(b) for a, b in pairs):
                continue
            lv, rv = lrow.get(left["field"]), rrow.get(right["field"])
            operator = definition.get("operator", "==") if bound else "=="
            if operator == "==":
                if lv != rv:
                    return False
            elif not (_number(lv) and _number(rv) and ORDER[operator](lv, rv)):
                return False
    return True


def _sum(definition: Mapping[str, Any], rows: Rows) -> bool:
    totals: list[int] = []
    for side in (definition["left"], definition["right"]):
        total = 0
        for row in rows.get(side["table"], ()):
            value = row.get(side["field"], 0)
            if not _integer(value):
                return False
            total += int(value)
        totals.append(total)
    return totals[0] == totals[1]


def evaluate(definition: Mapping[str, Any], rows: Rows) -> bool:
    """True when the invariant passes. An unknown kind fails."""
    kind = definition.get("kind")
    if kind == "join_equality":
        return _joined(definition, rows, bound=False)
    if kind == "bound":
        return _joined(definition, rows, bound=True)
    if kind == "sum_equality":
        return _sum(definition, rows)
    if kind == "uniqueness":
        seen: list[list[Any]] = []
        for row in rows.get(definition["table"], ()):
            values = [row.get(f) for f in definition["fields"]]
            if not all(_scalar(v) for v in values) or values in seen:
                return False
            seen.append(values)
        return True
    if kind == "existence":
        source, required = definition["source"], definition["required"]
        have = [row.get(required["field"]) for row in rows.get(required["table"], ())]
        for row in rows.get(source["table"], ()):
            value = row.get(source["field"])
            if not _scalar(value) or value not in have:
                return False
        return True
    return False
