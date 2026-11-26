"""Evaluate the declarative invariant vocabulary in bundle.md."""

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
        version_id = version.get("version_id")
        record_key = version.get("record_key")
        value = version.get("value")
        value_hash = version.get("value_hash")
        if not isinstance(version_id, str) or not isinstance(value_hash, str):
            errors.append("a version is missing version_id or value_hash")
            continue
        if sha256_jcs(value) != value_hash:
            errors.append(f"value hash mismatch for {version_id}")
        status = version.get("status")
        if status in {"live", "rederived"} and isinstance(record_key, str):
            prior = latest.get(record_key)
            if prior is None or _sequence(version) >= _sequence(prior):
                latest[record_key] = version
    rows: dict[str, list[JsonObject]] = {}
    for version in latest.values():
        table = version.get("table")
        value = version.get("value")
        if isinstance(table, str) and isinstance(value, dict):
            row = dict(value)
            row["__record_key"] = version.get("record_key")
            row["__version_id"] = version.get("version_id")
            rows.setdefault(table, []).append(row)
    return State(version_lines, rows, errors)


def evaluate(definition: JsonObject, rows: dict[str, list[JsonObject]]) -> tuple[str, str]:
    kind = definition.get("kind")
    if kind == "join_equality":
        return _join_equality(definition, rows)
    if kind == "sum_equality":
        return _sum_equality(definition, rows)
    if kind == "uniqueness":
        return _uniqueness(definition, rows)
    if kind == "bound":
        return _bound(definition, rows)
    if kind == "existence":
        return _existence(definition, rows)
    return "fail", f"unsupported invariant kind: {kind!r}"


def _join_equality(definition: JsonObject, rows: dict[str, list[JsonObject]]) -> tuple[str, str]:
    left = definition.get("left")
    right = definition.get("right")
    joins = definition.get("join")
    if not isinstance(left, dict) or not isinstance(right, dict) or not isinstance(joins, list):
        return "fail", "join_equality definition is incomplete"
    left_table, left_field = left.get("table"), left.get("field")
    right_table, right_field = right.get("table"), right.get("field")
    if (
        not isinstance(left_table, str)
        or not isinstance(left_field, str)
        or not isinstance(right_table, str)
        or not isinstance(right_field, str)
    ):
        return "fail", "join_equality fields are invalid"
    right_rows = rows.get(right_table, [])
    for left_row in rows.get(left_table, []):
        matches = [
            right_row for right_row in right_rows if _join_matches(left_row, right_row, joins)
        ]
        if not matches:
            return "fail", f"no matching {right_table} row for {left_row.get('__record_key')}"
        if not any(left_row.get(left_field) == right_row.get(right_field) for right_row in matches):
            return "fail", f"{left_field} disagrees for {left_row.get('__record_key')}"
    return "pass", f"{len(rows.get(left_table, []))} rows checked"


def _join_matches(left: JsonObject, right: JsonObject, joins: list[Any]) -> bool:
    for pair in joins:
        if not isinstance(pair, list) or len(pair) != 2:
            return False
        left_path, right_path = pair
        if not isinstance(left_path, str) or not isinstance(right_path, str):
            return False
        left_field = left_path.split(".", 1)[-1]
        right_field = right_path.split(".", 1)[-1]
        if left.get(left_field) != right.get(right_field):
            return False
    return True


def _sum_equality(definition: JsonObject, rows: dict[str, list[JsonObject]]) -> tuple[str, str]:
    left = definition.get("left")
    right = definition.get("right")
    if not isinstance(left, dict) or not isinstance(right, dict):
        return "fail", "sum_equality definition is incomplete"
    left_sum = _sum_field(left, rows)
    right_sum = _sum_field(right, rows)
    if left_sum is None or right_sum is None:
        return "fail", "sum_equality contains a non-numeric value"
    if left_sum != right_sum:
        return "fail", f"sums differ: {left_sum} != {right_sum}"
    return "pass", f"sums equal at {left_sum}"


def _sum_field(spec: JsonObject, rows: dict[str, list[JsonObject]]) -> int | float | None:
    table, field = spec.get("table"), spec.get("field")
    if not isinstance(table, str) or not isinstance(field, str):
        return None
    total: int | float = 0
    for row in rows.get(table, []):
        value = row.get(field, 0)
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return None
        total += value
    return total


def _uniqueness(definition: JsonObject, rows: dict[str, list[JsonObject]]) -> tuple[str, str]:
    table = definition.get("table")
    fields = definition.get("fields")
    if not isinstance(table, str):
        return "fail", "uniqueness table is missing"
    if isinstance(fields, str):
        fields = [fields]
    if not isinstance(fields, list) or not all(isinstance(field, str) for field in fields):
        return "fail", "uniqueness fields are invalid"
    seen: set[tuple[Any, ...]] = set()
    for row in rows.get(table, []):
        key = tuple(row.get(field) for field in fields)
        if key in seen:
            return "fail", f"duplicate {table} key {key!r}"
        seen.add(key)
    return "pass", f"{len(seen)} unique rows checked"


def _bound(definition: JsonObject, rows: dict[str, list[JsonObject]]) -> tuple[str, str]:
    table, field = definition.get("table"), definition.get("field")
    if not isinstance(table, str) or not isinstance(field, str):
        return "fail", "bound fields are invalid"
    lower = _number(definition, "min", "minimum", "lower")
    upper = _number(definition, "max", "maximum", "upper")
    for row in rows.get(table, []):
        value = row.get(field)
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return "fail", f"{table}.{field} is not numeric"
        if lower is not None and value < lower:
            return "fail", f"{table}.{field} is below {lower}"
        if upper is not None and value > upper:
            return "fail", f"{table}.{field} is above {upper}"
    return "pass", f"{len(rows.get(table, []))} values within bounds"


def _number(definition: JsonObject, *names: str) -> float | int | None:
    for name in names:
        value = definition.get(name)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return value
    return None


def _existence(definition: JsonObject, rows: dict[str, list[JsonObject]]) -> tuple[str, str]:
    table = definition.get("table")
    if not isinstance(table, str):
        return "fail", "existence table is missing"
    candidates = rows.get(table, [])
    record_key = definition.get("record_key")
    if isinstance(record_key, str):
        found = any(row.get("__record_key") == record_key for row in candidates)
    else:
        field, expected = definition.get("field"), definition.get("value")
        if isinstance(field, str):
            found = any(row.get(field) == expected for row in candidates)
        else:
            where = definition.get("where")
            if isinstance(where, dict):
                found = any(
                    all(row.get(key) == value for key, value in where.items()) for row in candidates
                )
            else:
                found = bool(candidates)
    return ("pass", "required row exists") if found else ("fail", "required row is absent")


def _sequence(version: JsonObject) -> int:
    value = version.get("seq_no")
    return value if isinstance(value, int) else 0
