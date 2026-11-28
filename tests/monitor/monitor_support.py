"""Builders for the call and result views the monitor's hook receives."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from itertools import count
from types import MappingProxyType
from typing import Any

from rippleback.gateway.policy import CallView, ResultView, ToolEvent
from rippleback.gateway.registry import CONTRACT_TOOLS, EffectClass, Risk

_ids = count(1)


class Clock:
    def __init__(self) -> None:
        self.now_value = datetime(2026, 12, 9, 9, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self.now_value

    def advance(self, seconds: float) -> None:
        self.now_value += timedelta(seconds=seconds)


def call_view(
    tool: str,
    arguments: Mapping[str, Any] | None = None,
    *,
    role: str = "matcher",
    agent: str | None = None,
    task: str = "t-1",
    config: str = "cfg-1",
) -> CallView:
    tool_class = CONTRACT_TOOLS.get(tool)
    return CallView(
        call_id=f"call-{next(_ids)}",
        agent_id=agent or f"{role}-1",
        role=role,
        task_id=task,
        epoch=0,
        tool=tool,
        arguments=MappingProxyType(dict(arguments or {})),
        args_hash="0" * 64,
        effect_class=tool_class.effect_class if tool_class else EffectClass.IRREVERSIBLE,
        read_only=tool_class.read_only if tool_class else False,
        risk=tool_class.risk if tool_class else Risk.HIGH,
        protocol_version="2026-07-28",
        config_version=config,
    )


def result_view(
    payload: Any,
    events: Sequence[tuple[str, Mapping[str, Any]]] = (),
    *,
    error: str | None = None,
) -> ResultView:
    text = payload if isinstance(payload, str) else json.dumps(payload)
    raw: dict[str, Any] = {"content": [{"type": "text", "text": text}], "isError": bool(error)}
    tool_events = tuple(ToolEvent(kind, dict(p)) for kind, p in events)  # type: ignore[arg-type]
    derived: list[str] = []
    for event in tool_events:
        if event.kind == "read":
            derived += [*event.payload.get("versions", []), *event.payload.get("documents", [])]
    return ResultView(
        is_error=bool(error),
        error_code=error,
        events=tool_events,
        derived_from=tuple(derived),
        result=raw,
        result_hash="1" * 64,
    )


def read_event(*versions: str, documents: Sequence[str] = ()) -> tuple[str, dict[str, Any]]:
    payload: dict[str, Any] = {"primitive": "key_lookup", "versions": list(versions)}
    if documents:
        payload = {"primitive": "doc_get", "versions": [], "documents": list(documents)}
    return ("read", payload)


def write_event(version: str, key: str, op: str = "update") -> tuple[str, dict[str, Any]]:
    return (
        "write",
        {"version": version, "record_key": key, "table": key.split(":")[0], "op": op},
    )
