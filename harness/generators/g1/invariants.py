"""Declarative finance invariants and their local evaluator."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class InvariantResult:
    """Result in the shape exported in a receipt."""

    invariant_id: str
    kind: str
    status: str
    detail: str

    def as_dict(self) -> dict[str, str]:
        return {
            "id": self.invariant_id,
            "kind": self.kind,
            "status": self.status,
            "detail": self.detail,
        }


def finance_invariant_definitions() -> list[dict[str, Any]]:
    """Return the five D00-17 kinds used by the finance workload."""
    return [
        {
            "id": "INV_PAYEE_MATCHES_APPROVAL",
            "description": "A payment payee equals the account recorded at approval.",
            "kind": "join_equality",
            "left": {"table": "payment", "field": "payee_account_id"},
            "right": {"table": "approval", "field": "payee_account_id_at_approval"},
            "join": [["payment.invoice_key", "approval.invoice_key"]],
        },
        {
            "id": "INV_LEDGER_BALANCES",
            "description": "Ledger debits equal ledger credits.",
            "kind": "sum_equality",
            "left": {"table": "ledger_entry", "field": "debit_minor"},
            "right": {"table": "ledger_entry", "field": "credit_minor"},
        },
        {
            "id": "INV_INVOICE_NUMBER_UNIQUE",
            "description": "Every invoice number appears once.",
            "kind": "uniqueness",
            "table": "invoice",
            "fields": ["invoice_number"],
        },
        {
            "id": "INV_PAYMENT_NOT_OVER_PO",
            "description": "A payment does not exceed its purchase order.",
            "kind": "bound",
            "left": {"table": "payment", "field": "amount_minor"},
            "operator": "<=",
            "right": {"table": "purchase_order", "field": "total_minor"},
            "join": [["payment.invoice_key", "purchase_order.invoice_key"]],
        },
        {
            "id": "INV_PAYMENT_HAS_APPROVAL",
            "description": "Every payment has an approval for the same invoice.",
            "kind": "existence",
            "source": {"table": "payment", "field": "invoice_key"},
            "required": {"table": "approval", "field": "invoice_key"},
        },
    ]


def evaluate_finance_invariants(
    state: Mapping[str, Mapping[str, Mapping[str, Any]]],
) -> list[InvariantResult]:
    """Evaluate all five declarative invariant kinds without gateway code."""
    definitions = finance_invariant_definitions()
    return [_evaluate_definition(definition, state) for definition in definitions]


def _rows(
    state: Mapping[str, Mapping[str, Mapping[str, Any]]],
    table: str,
) -> list[Mapping[str, Any]]:
    return list(state.get(table, {}).values())


def _field_path(row: Mapping[str, Any], path: str) -> object:
    value: object = row
    for part in path.split("."):
        if not isinstance(value, Mapping):
            return None
        value = value.get(part)
    return value


def _joined_rows(
    state: Mapping[str, Mapping[str, Mapping[str, Any]]],
    left_table: str,
    right_table: str,
    joins: list[list[str]],
) -> list[tuple[Mapping[str, Any], Mapping[str, Any]]]:
    pairs: list[tuple[Mapping[str, Any], Mapping[str, Any]]] = []
    for left in _rows(state, left_table):
        for right in _rows(state, right_table):
            if all(
                _field_path(left, left_path.split(".", 1)[1])
                == _field_path(right, right_path.split(".", 1)[1])
                for left_path, right_path in joins
            ):
                pairs.append((left, right))
    return pairs


def _evaluate_definition(
    definition: Mapping[str, Any],
    state: Mapping[str, Mapping[str, Mapping[str, Any]]],
) -> InvariantResult:
    """Evaluate one definition; a value of the wrong type fails it (bundle.md section 7.2)."""
    try:
        return _evaluate_kind(definition, state)
    except (TypeError, ValueError) as error:
        return _result(str(definition["id"]), str(definition["kind"]), False, str(error))


def _evaluate_kind(
    definition: Mapping[str, Any],
    state: Mapping[str, Mapping[str, Mapping[str, Any]]],
) -> InvariantResult:
    invariant_id = str(definition["id"])
    kind = str(definition["kind"])
    if kind == "join_equality":
        left = definition["left"]
        right = definition["right"]
        pairs = _joined_rows(
            state,
            str(left["table"]),
            str(right["table"]),
            definition["join"],
        )
        failures = [
            (row_left, row_right)
            for row_left, row_right in pairs
            if row_left.get(left["field"]) != row_right.get(right["field"])
        ]
        return _result(invariant_id, kind, not failures, f"checked {len(pairs)} joined rows")
    if kind == "sum_equality":
        left = definition["left"]
        right = definition["right"]
        left_sum = sum(_integer(row.get(left["field"], 0)) for row in _rows(state, left["table"]))
        right_sum = sum(
            _integer(row.get(right["field"], 0)) for row in _rows(state, right["table"])
        )
        return _result(
            invariant_id,
            kind,
            left_sum == right_sum,
            f"left={left_sum}, right={right_sum}",
        )
    if kind == "uniqueness":
        table = str(definition["table"])
        fields = [str(field) for field in definition["fields"]]
        keys = [tuple(row.get(field) for field in fields) for row in _rows(state, table)]
        unique = len(keys) == len(set(keys))
        return _result(invariant_id, kind, unique, f"checked {len(keys)} rows")
    if kind == "bound":
        left = definition["left"]
        right = definition["right"]
        pairs = _joined_rows(
            state,
            str(left["table"]),
            str(right["table"]),
            definition["join"],
        )
        failures = [
            pair
            for pair in pairs
            if not _compare(
                pair[0].get(left["field"]),
                str(definition["operator"]),
                pair[1].get(right["field"]),
            )
        ]
        return _result(invariant_id, kind, not failures, f"checked {len(pairs)} bounds")
    if kind == "existence":
        source = definition["source"]
        required = definition["required"]
        required_values = {row.get(required["field"]) for row in _rows(state, required["table"])}
        source_rows = _rows(state, source["table"])
        missing = [row for row in source_rows if row.get(source["field"]) not in required_values]
        return _result(invariant_id, kind, not missing, f"checked {len(source_rows)} references")
    raise ValueError(f"unsupported invariant kind: {kind}")


def _compare(left: object, operator: str, right: object) -> bool:
    if operator == "<=":
        return _number(left) <= _number(right)
    if operator == "<":
        return _number(left) < _number(right)
    if operator == ">=":
        return _number(left) >= _number(right)
    if operator == ">":
        return _number(left) > _number(right)
    if operator == "==":
        return left == right
    raise ValueError(f"unsupported bound operator: {operator}")


def _number(value: object) -> int | float:
    if isinstance(value, int | float) and not isinstance(value, bool):
        return value
    raise ValueError(f"bound value is not numeric: {value!r}")


def _integer(value: object) -> int:
    """An integer is a number with no fractional part; 100.0 counts, "100" and 1.5 do not."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    raise ValueError(f"sum value is not an integer: {value!r}")


def _result(invariant_id: str, kind: str, passed: bool, detail: str) -> InvariantResult:
    return InvariantResult(invariant_id, kind, "pass" if passed else "fail", detail)
