"""Validation of event payloads against contracts/events.schema.json.

The gateway validates what tool servers send before it enters the append-only log, because a
malformed event cannot be removed later. Events the gateway builds itself are checked against the
same schema in the tests instead, to keep the hot path short.

The contract is read from `RB_CONTRACTS_DIR` when set (the container image copies `contracts/`
there), otherwise from the repository checkout this package lives in.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from functools import cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator


def contracts_dir() -> Path:
    configured = os.environ.get("RB_CONTRACTS_DIR")
    if configured:
        return Path(configured)
    return Path(__file__).resolve().parents[2] / "contracts"


@cache
def event_schema() -> dict[str, Any]:
    path = contracts_dir() / "events.schema.json"
    schema: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return schema


_DEFS = "#/$defs/"


def _inline(node: object, defs: Mapping[str, Any], seen: frozenset[str]) -> object:
    """Replace local `$ref`s by their targets; a `$ref` with siblings becomes `allOf`.

    Equivalent for non-recursive definitions, and about twice as fast to evaluate, because
    jsonschema resolves every `$ref` again on each validation.
    """
    if isinstance(node, list):
        return [_inline(item, defs, seen) for item in node]
    if not isinstance(node, dict):
        return node
    ref = node.get("$ref")
    rest = {str(k): _inline(v, defs, seen) for k, v in node.items() if k != "$ref"}
    if not (isinstance(ref, str) and ref.startswith(_DEFS)):
        return {**rest, "$ref": ref} if ref is not None else rest
    name = ref[len(_DEFS) :]
    if name in seen:
        raise ValueError(f"recursive definition {name}")
    target = _inline(defs[name], defs, seen | {name})
    return {"allOf": [target, rest]} if rest else target


@cache
def _payload_validator(kind: str) -> Draft202012Validator:
    root = event_schema()
    definition = f"p_{kind}"
    if definition not in root["$defs"]:
        raise KeyError(f"no payload definition for event kind {kind!r}")
    try:
        inlined = _inline(root["$defs"][definition], root["$defs"], frozenset({definition}))
        assert isinstance(inlined, dict)
        return Draft202012Validator({"$schema": root["$schema"], **inlined})
    except ValueError:
        schema = {"$schema": root["$schema"], "$defs": root["$defs"], "$ref": _DEFS + definition}
        return Draft202012Validator(schema)


@cache
def _sealed_validator() -> Draft202012Validator:
    return Draft202012Validator(event_schema())


@cache
def _body_validator() -> Draft202012Validator:
    root = event_schema()
    schema = {"$schema": root["$schema"], "$defs": root["$defs"], "$ref": "#/$defs/event_body"}
    return Draft202012Validator(schema)


def _messages(validator: Draft202012Validator, instance: object) -> list[str]:
    errors = sorted(validator.iter_errors(instance), key=lambda error: list(error.absolute_path))
    return [
        f"{'/'.join(str(p) for p in error.absolute_path) or '<root>'}: {error.message}"
        for error in errors
    ]


def payload_errors(kind: str, payload: Mapping[str, Any]) -> list[str]:
    """Schema errors of one event payload; empty when it is valid."""
    return _messages(_payload_validator(kind), payload)


def event_errors(event: Mapping[str, Any], *, sealed: bool = True) -> list[str]:
    """Schema errors of a whole event: sealed (with chain fields) or a body."""
    validator = _sealed_validator() if sealed else _body_validator()
    return _messages(validator, event)
