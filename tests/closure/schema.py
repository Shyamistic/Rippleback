"""Load contracts/ for the closure tests: the ten test vectors and an event-body validator."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

REPO = Path(__file__).resolve().parents[2]
CONTRACTS = REPO / "contracts"
FIXTURES = CONTRACTS / "fixtures"


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def closure_examples() -> list[dict[str, Any]]:
    data = load_json(FIXTURES / "closure" / "closure_examples.json")
    examples: list[dict[str, Any]] = data["examples"]
    return examples


def event_body_validator() -> Draft202012Validator:
    events = load_json(CONTRACTS / "events.schema.json")
    registry: Registry[Any] = Registry().with_resource(
        events["$id"], Resource.from_contents(events)
    )
    return Draft202012Validator({"$ref": events["$id"] + "#/$defs/event_body"}, registry=registry)


def schema_errors(bodies: list[dict[str, Any]]) -> list[str]:
    validator = event_body_validator()
    errors: list[str] = []
    for body in bodies:
        for error in validator.iter_errors(body):
            errors.append(f"seq {body.get('seq')}: {list(error.absolute_path)}: {error.message}")
    return errors
