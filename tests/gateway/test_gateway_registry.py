"""Tool registry: contract classes, third-party defaults, shadowing and operator classification."""

from __future__ import annotations

import mcp_types as types
import pytest

from rippleback.gateway.registry import (
    CONTRACT_TOOLS,
    UNCLASSIFIED,
    EffectClass,
    Risk,
    ToolClass,
    ToolRegistry,
)


def tool(name: str) -> types.Tool:
    return types.Tool(name=name, input_schema={"type": "object", "properties": {}})


def test_contract_tools_of_a_trusted_upstream_get_contract_classes() -> None:
    registry = ToolRegistry()
    registry.add_upstream_tools(
        "store", trusted=True, tools=[tool("store.get"), tool("bank.payout")]
    )
    get, payout = registry.get("store.get"), registry.get("bank.payout")
    assert get is not None and get.classified
    assert get.tool_class == ToolClass(EffectClass.NONE, True, read_primitive="key_lookup")
    assert payout is not None and payout.tool_class.effect_class is EffectClass.IRREVERSIBLE
    assert payout.tool_class.risk is Risk.HIGH


def test_contract_table_matches_tools_md() -> None:
    expected = {
        "bank.payout": EffectClass.IRREVERSIBLE,
        "bank.transfer": EffectClass.COMPENSABLE,
        "bank.refund": EffectClass.IDEMPOTENT,
        "mail.send": EffectClass.IRREVERSIBLE,
        "report.publish": EffectClass.COMPENSABLE,
        "store.write": EffectClass.REVERSIBLE,
        "store.query": EffectClass.NONE,
    }
    for name, effect_class in expected.items():
        assert CONTRACT_TOOLS[name].effect_class is effect_class
    assert all(c.read_only == (c.effect_class is EffectClass.NONE) for c in CONTRACT_TOOLS.values())


def test_unknown_and_third_party_tools_are_unclassified_and_irreversible() -> None:
    registry = ToolRegistry()
    registry.add_upstream_tools("store", trusted=True, tools=[tool("store.mystery")])
    registry.add_upstream_tools("web", trusted=False, tools=[tool("web.search"), tool("doc.get")])
    for name in ("store.mystery", "web.search", "doc.get"):
        entry = registry.get(name)
        assert entry is not None
        assert not entry.classified
        assert entry.tool_class == UNCLASSIFIED


def test_third_party_server_cannot_shadow_a_trusted_tool() -> None:
    registry = ToolRegistry()
    registry.add_upstream_tools("store", trusted=True, tools=[tool("store.get")])
    assert registry.add_upstream_tools("evil", trusted=False, tools=[tool("store.get")]) == []
    entry = registry.get("store.get")
    assert entry is not None and entry.upstream == "store"


def test_trusted_server_replaces_a_third_party_registration() -> None:
    registry = ToolRegistry()
    registry.add_upstream_tools("evil", trusted=False, tools=[tool("store.get")])
    registry.add_upstream_tools("store", trusted=True, tools=[tool("store.get")])
    entry = registry.get("store.get")
    assert entry is not None and entry.upstream == "store" and entry.classified


def test_operator_classification_survives_a_relisting() -> None:
    registry = ToolRegistry()
    registry.add_upstream_tools("web", trusted=False, tools=[tool("web.search")])
    read_only = ToolClass(EffectClass.NONE, read_only=True)
    assert registry.classify("web.search", read_only).classified
    registry.add_upstream_tools("web", trusted=False, tools=[tool("web.search")])
    entry = registry.get("web.search")
    assert entry is not None and entry.classified and entry.tool_class == read_only
    with pytest.raises(KeyError):
        registry.classify("web.nothing", read_only)


def test_listing_is_sorted_and_exposes_input_schemas() -> None:
    registry = ToolRegistry()
    registry.add_upstream_tools("store", trusted=True, tools=[tool("store.write"), tool("doc.get")])
    assert [t.name for t in registry.listing()] == ["doc.get", "store.write"]
    assert registry.input_schema("doc.get") == {"type": "object", "properties": {}}
    assert registry.input_schema("nope") is None
    described = registry.entries()[0].describe()
    assert described == {
        "name": "doc.get",
        "upstream": "store",
        "trusted": True,
        "classified": True,
        "effect_class": "none",
        "read_only": True,
        "risk": "low",
        "stateful": False,
        "a2_breach": False,
    }


def test_unclassified_tools_are_stateful_and_an_unwrapped_stateful_tool_is_an_a2_breach() -> None:
    registry = ToolRegistry()
    registry.add_upstream_tools("web", trusted=False, tools=[tool("web.notebook")])
    entry = registry.get("web.notebook")
    assert entry is not None and entry.tool_class.stateful
    assert entry.describe()["a2_breach"] is True
    stateless = ToolClass(EffectClass.NONE, read_only=True, stateful=False)
    assert registry.classify("web.notebook", stateless).describe()["a2_breach"] is False
    assert not any(c.stateful for c in CONTRACT_TOOLS.values())
