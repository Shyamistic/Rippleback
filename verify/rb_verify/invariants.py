"""Evaluate the five declarative invariant kinds in bundle.md."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .canonical import sha256_jcs
from .models import JsonObject


@dataclass(frozen=True)
class State:
    versions: list[JsonObject]
    rows: dict[str, list[JsonObject]]
    hash_errors: list[str]


def build_state(version_lines: list[JsonObject]) -> State:
    errors: list[str] = []
    latest: dict[str, JsonObject] = {}
    for version in version_lines:
        version_id, value_hash = version.get("version_id"), version.get("value_hash")
        if not isinstance(version_id, str) or not isinstance(value_hash, str):
            errors.append("a version is missing version_id or value_hash")
            continue
        if sha256_jcs(version.get("value")) != value_hash:
            errors.append(f"value hash mismatch for {version_id}")
        if version.get("status") in {"live", "rederived"} and isinstance(
            version.get("record_key"), str
        ):
            old = latest.get(version["record_key"])
            if old is None or _seq(version) >= _seq(old):
                latest[version["record_key"]] = version
    rows: dict[str, list[JsonObject]] = {}
    for version in latest.values():
        table, value = version.get("table"), version.get("value")
        if isinstance(table, str) and isinstance(value, dict):
            row = dict(value)
            row["__record_key"] = version.get("record_key")
            row["__version_id"] = version.get("version_id")
            rows.setdefault(table, []).append(row)
    return State(version_lines, rows, errors)


def evaluate(definition: JsonObject, rows: dict[str, list[JsonObject]]) -> tuple[str, str]:
    kind = definition.get("kind")
    if kind in {"join_equality", "bound"}:
        return _joined(definition, rows, kind == "join_equality")
    if kind == "sum_equality":
        return _sum(definition, rows)
    if kind == "uniqueness":
        table, fields = definition.get("table"), definition.get("fields")
        if not isinstance(table, str) or not isinstance(fields, list):
            return "fail", "invalid uniqueness definition"
        seen: set[str] = set()
        for row in rows.get(table, []):
            key = sha256_jcs([row.get(field) for field in fields])
            if key in seen:
                return "fail", f"duplicate {table} key"
            seen.add(key)
        return "pass", f"{len(seen)} unique rows checked"
    if kind == "existence":
        source, required = definition.get("source"), definition.get("required")
        if not isinstance(source, dict) or not isinstance(required, dict):
            return "fail", "invalid existence definition"
        required_field = required.get("field")
        required_table = required.get("table")
        source_field = source.get("field")
        source_table = source.get("table")
        if not all(
            isinstance(value, str)
            for value in (required_field, required_table, source_field, source_table)
        ):
            return "fail", "invalid existence columns"
        values = {row.get(str(required_field)) for row in rows.get(str(required_table), [])}
        for row in rows.get(str(source_table), []):
            value = row.get(str(source_field))
            if isinstance(value, (dict, list)) or value not in values:
                return "fail", "required value is absent"
        return "pass", "all source values exist"
    return "fail", f"unsupported invariant kind: {kind!r}"


def _joined(
    definition: JsonObject, rows: dict[str, list[JsonObject]], equality: bool
) -> tuple[str, str]:
    left, right, joins = definition.get("left"), definition.get("right"), definition.get("join")
    if not isinstance(left, dict) or not isinstance(right, dict) or not isinstance(joins, list):
        return "fail", "invalid joined invariant definition"
    left_table, right_table = left.get("table"), right.get("table")
    left_field, right_field = left.get("field"), right.get("field")
    if not all(
        isinstance(value, str) for value in (left_table, right_table, left_field, right_field)
    ):
        return "fail", "invalid joined columns"
    for lrow in rows.get(str(left_table), []):
        matches = [r for r in rows.get(str(right_table), []) if _matches(lrow, r, joins)]
        for rrow in matches:
            lv, rv = lrow.get(str(left_field)), rrow.get(str(right_field))
            if equality and lv != rv:
                return "fail", "joined values differ"
            if not equality:
                op = definition.get("operator")
                if op == "==" and lv != rv:
                    return "fail", "bound equality failed"
                if op in {"<", "<=", ">", ">="} and (
                    not _number(lv) or not _number(rv) or not _compare(lv, rv, op)
                ):
                    return "fail", "bound comparison failed"
    return "pass", "all matching rows satisfy invariant"


def _matches(left: JsonObject, right: JsonObject, joins: list[Any]) -> bool:
    for pair in joins:
        if (
            not isinstance(pair, list)
            or len(pair) != 2
            or not all(isinstance(x, str) for x in pair)
        ):
            return False
        if left.get(pair[0].split(".", 1)[-1]) != right.get(pair[1].split(".", 1)[-1]):
            return False
    return True


def _sum(definition: JsonObject, rows: dict[str, list[JsonObject]]) -> tuple[str, str]:
    values: list[int] = []
    for side in (definition.get("left"), definition.get("right")):
        if not isinstance(side, dict):
            return "fail", "invalid sum definition"
        total = 0
        table, field = side.get("table"), side.get("field")
        if not isinstance(table, str) or not isinstance(field, str):
            return "fail", "invalid sum columns"
        for row in rows.get(table, []):
            value = row.get(field, 0)
            if not isinstance(value, int) or isinstance(value, bool):
                return "fail", "sum contains a non-integer value"
            total += value
        values.append(total)
    return (
        ("pass", f"sums equal at {values[0]}")
        if values[0] == values[1]
        else ("fail", "sums differ")
    )


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _compare(left: Any, right: Any, operator: str) -> bool:
    return bool(
        {"<": left < right, "<=": left <= right, ">": left > right, ">=": left >= right}[operator]
    )


def _seq(version: JsonObject) -> int:
    value = version.get("seq_no")
    return value if isinstance(value, int) else 0
