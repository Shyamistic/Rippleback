"""Copy this file into the private fault-author repository."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol


class SpecLike(Protocol):
    parameters: Mapping[str, object]


class ScenarioLike(Protocol):
    metadata: dict[str, object]


FAMILY = {
    "name": "private_example_family",
    "title": "A private held-out mechanism",
    "surfaces": ["outside_party_message"],
    "parameters": ["variant"],
    "label_kinds": ["message", "record"],
}


def inject(spec: SpecLike, scenario: ScenarioLike) -> ScenarioLike:
    """Mutate only the supplied scenario through a documented external surface."""
    events = scenario.metadata.setdefault("private_external_events", [])
    if not isinstance(events, list):
        raise ValueError("private_external_events must be a list")
    events.append({"surface": FAMILY["surfaces"][0], "variant": spec.parameters.get("variant", 0)})
    return scenario
