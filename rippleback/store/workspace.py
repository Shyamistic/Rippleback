"""General workspace tools for the any-prompt path (R9): documents, notes, records, a calculator.
They are served by the store's MCP server, so the gateway captures every call like a `store.*`
call. Each one is built from the store's own versioned operations, so each write is a version with a
writer, the closure can follow it and a repair restores it with `store.restore`:
- `ws.create`, `ws.read`, `ws.update`, `ws.delete`, `ws.list`: versioned documents and notes
  (table `workspace_doc`, `kind` is `document` or `note`);
- `rec.put`, `rec.get`, `rec.list`, `rec.delete`: structured records in named collections
  (table `workspace_record`, one record per collection and id, created or updated by `rec.put`);
- `calc.eval`, `calc.stats`: arithmetic and summary statistics. They read and write nothing.
Nothing here reaches the network; the sandbox has no internet and no real-world effect.
"""

from __future__ import annotations

import ast
import math
import operator
import re
import statistics
from collections.abc import Callable, Mapping
from typing import Any

from .server import Store, StoreError

DOC_TABLE = "workspace_doc"
RECORD_TABLE = "workspace_record"
KINDS = ("document", "note")
MAX_TEXT = 20_000
MAX_FIELDS = 40
_SLUG = re.compile(r"[^A-Za-z0-9._-]+")
_EXPR_LIMIT = 500


def slug(text: str, fallback: str = "untitled") -> str:
    cleaned = _SLUG.sub("-", text.strip()).strip("-.")[:100]
    return cleaned or fallback


def _text(value: object, name: str, *, required: bool = True) -> str:
    if value is None and not required:
        return ""
    if not isinstance(value, str) or (required and not value.strip()):
        raise StoreError("RB_INVALID", f"{name} must be a non-empty string")
    if len(value) > MAX_TEXT:
        raise StoreError("RB_INVALID", f"{name} is longer than {MAX_TEXT} characters")
    return value


def _merge(*results: Mapping[str, Any]) -> dict[str, Any]:
    """One `_meta` block for a call made of several store operations."""
    reads: list[str] = []
    writes: list[str] = []
    predicate: str | None = None
    for result in results:
        block = result.get("_meta", {}).get("rippleback", {})
        reads += [r for r in block.get("reads", []) if r not in reads]
        writes += [w for w in block.get("writes", []) if w not in writes]
        predicate = block.get("predicate_id", predicate)
    meta: dict[str, Any] = {"reads": reads, "writes": writes}
    if predicate is not None:
        meta["predicate_id"] = predicate
    return {"_meta": {"rippleback": meta}}


class Workspace:
    def __init__(self, store: Store) -> None:
        self.store = store
        self.methods: dict[str, Callable[..., dict[str, Any]]] = {
            "ws.create": self.create,
            "ws.read": self.read,
            "ws.update": self.update,
            "ws.delete": self.delete,
            "ws.list": self.list,
            "rec.put": self.rec_put,
            "rec.get": self.rec_get,
            "rec.list": self.rec_list,
            "rec.delete": self.rec_delete,
            "calc.eval": calc_eval,
            "calc.stats": calc_stats,
        }

    # -- documents and notes ----------------------------------------------------------------
    def create(
        self, title: str, body: str, kind: str = "document", doc_id: str | None = None
    ) -> dict[str, Any]:
        if kind not in KINDS:
            raise StoreError("RB_INVALID", "kind must be document or note")
        title = _text(title, "title")
        identifier = slug(doc_id if isinstance(doc_id, str) and doc_id.strip() else title)
        value = {
            "doc_id": identifier,
            "kind": kind,
            "title": title,
            "body": _text(body, "body", required=False),
            "revision": 1,
        }
        made = self.store.create(DOC_TABLE, value)
        return {**made, **_merge(made)}

    def read(self, doc_id: str) -> dict[str, Any]:
        got = self.store.get(f"{DOC_TABLE}:{slug(doc_id)}")
        return {**got, **_merge(got)}

    def update(
        self,
        doc_id: str,
        body: str | None = None,
        title: str | None = None,
        append: str | None = None,
    ) -> dict[str, Any]:
        key = f"{DOC_TABLE}:{slug(doc_id)}"
        got = self.store.get(key)
        value = dict(got["record"])
        if body is not None:
            value["body"] = _text(body, "body", required=False)
        if append is not None:
            value["body"] = f"{value.get('body', '')}\n{_text(append, 'append')}".lstrip("\n")
        if title is not None:
            value["title"] = _text(title, "title")
        if len(str(value.get("body", ""))) > MAX_TEXT:
            raise StoreError("RB_INVALID", f"body is longer than {MAX_TEXT} characters")
        value["revision"] = int(value.get("revision", 1)) + 1
        wrote = self.store.write(key, got["version"], value)
        return {**wrote, **_merge(got, wrote)}

    def delete(self, doc_id: str) -> dict[str, Any]:
        key = f"{DOC_TABLE}:{slug(doc_id)}"
        got = self.store.get(key)
        gone = self.store.delete(key, got["version"])
        return {**gone, **_merge(got, gone)}

    def list(self, kind: str | None = None) -> dict[str, Any]:
        clauses = [{"field": "kind", "op": "eq", "value": kind}] if kind else []
        found = self.store.query(DOC_TABLE, {"op": "and", "clauses": clauses})
        rows = [
            {
                "doc_id": r["record"]["doc_id"],
                "kind": r["record"]["kind"],
                "title": r["record"]["title"],
                "revision": r["record"].get("revision", 1),
            }
            for r in found["records"]
        ]
        return {"documents": rows, **_merge(found)}

    # -- structured records -----------------------------------------------------------------
    @staticmethod
    def _record_key(collection: str, identifier: str) -> tuple[str, str]:
        name = f"{slug(_text(collection, 'collection'))}.{slug(_text(identifier, 'id'))}"
        return name, f"{RECORD_TABLE}:{name}"

    def rec_put(self, collection: str, id: str, fields: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(fields, dict) or not fields or len(fields) > MAX_FIELDS:
            raise StoreError("RB_INVALID", f"fields must be an object of 1 to {MAX_FIELDS} fields")
        name, key = self._record_key(collection, id)
        value = {
            "record_id": name,
            "collection": slug(collection),
            "id": slug(id),
            "fields": dict(fields),
        }
        try:
            got = self.store.get(key)
        except StoreError as error:
            if error.code != "RB_NOT_FOUND":
                raise
            made = self.store.create(RECORD_TABLE, value)
            return {**made, **_merge(made), "created": True}
        merged = {**got["record"].get("fields", {}), **fields}
        wrote = self.store.write(key, got["version"], {**value, "fields": merged})
        return {**wrote, **_merge(got, wrote), "created": False}

    def rec_get(self, collection: str, id: str) -> dict[str, Any]:
        got = self.store.get(self._record_key(collection, id)[1])
        return {**got, **_merge(got)}

    def rec_list(self, collection: str, where: dict[str, Any] | None = None) -> dict[str, Any]:
        found = self.store.query(
            RECORD_TABLE,
            {
                "op": "and",
                "clauses": [{"field": "collection", "op": "eq", "value": slug(collection)}],
            },
        )
        rows = [r["record"] for r in found["records"]]
        for name, wanted in (where or {}).items():
            rows = [r for r in rows if r.get("fields", {}).get(name) == wanted]
        return {"records": rows, "count": len(rows), **_merge(found)}

    def rec_delete(self, collection: str, id: str) -> dict[str, Any]:
        key = self._record_key(collection, id)[1]
        got = self.store.get(key)
        gone = self.store.delete(key, got["version"])
        return {**gone, **_merge(got, gone)}


# -- calculator -----------------------------------------------------------------------------
_BINARY: dict[type, Callable[[Any, Any], Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY: dict[type, Callable[[Any], Any]] = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "sum": lambda *a: sum(a[0]) if len(a) == 1 and isinstance(a[0], list | tuple) else sum(a),
    "sqrt": math.sqrt,
    "avg": lambda *a: statistics.fmean(a[0] if len(a) == 1 and isinstance(a[0], list) else a),
}
_NAMES: dict[str, float] = {"pi": math.pi, "e": math.e}


def _eval(node: ast.AST) -> Any:  # noqa: ANN401
    if isinstance(node, ast.Constant) and isinstance(node.value, int | float):
        if isinstance(node.value, bool):
            raise ValueError("booleans are not numbers")
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("the exponent is too large")
        return _BINARY[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _UNARY[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.Name) and node.id in _NAMES:
        return _NAMES[node.id]
    if isinstance(node, ast.List | ast.Tuple):
        return [_eval(item) for item in node.elts]
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in _FUNCTIONS
        and not node.keywords
    ):
        return _FUNCTIONS[node.func.id](*[_eval(arg) for arg in node.args])
    raise ValueError(
        "only numbers, + - * / // % **, parentheses, pi, e and abs, round, min, max, "
        "sum, avg, sqrt are allowed"
    )


def _clean(number: float) -> float | int:
    if isinstance(number, int):
        return number
    rounded = round(number, 10)
    return int(rounded) if rounded == int(rounded) and abs(rounded) < 1e15 else rounded


def calc_eval(expression: str) -> dict[str, Any]:
    if not isinstance(expression, str) or not expression.strip():
        raise StoreError("RB_INVALID", "expression must be a non-empty string")
    if len(expression) > _EXPR_LIMIT:
        raise StoreError("RB_INVALID", f"expression is longer than {_EXPR_LIMIT} characters")
    try:
        value = _eval(
            ast.parse(re.sub(r"(?<=\d),(?=\d{3}\b)", "", expression.strip()), mode="eval").body
        )
        if isinstance(value, list):
            raise ValueError("the result is a list, not a number")
        result = _clean(value)
    except (ValueError, SyntaxError, ZeroDivisionError, OverflowError, TypeError) as error:
        raise StoreError("RB_INVALID", f"cannot calculate that: {error}") from error
    return {"expression": expression, "result": result, **_merge()}


def calc_stats(values: list[float]) -> dict[str, Any]:
    if (
        not isinstance(values, list)
        or not values
        or len(values) > 10_000
        or not all(isinstance(v, int | float) and not isinstance(v, bool) for v in values)
    ):
        raise StoreError("RB_INVALID", "values must be a list of 1 to 10000 numbers")
    stats: dict[str, Any] = {
        "count": len(values),
        "sum": _clean(sum(values)),
        "mean": _clean(statistics.fmean(values)),
        "median": _clean(statistics.median(values)),
        "min": _clean(min(values)),
        "max": _clean(max(values)),
    }
    if len(values) > 1:
        stats["stdev"] = _clean(statistics.stdev(values))
    return {**stats, **_merge()}
