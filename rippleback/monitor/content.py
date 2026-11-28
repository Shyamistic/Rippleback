"""Reading business content out of call arguments and tool results.

The ledger holds hashes, not values, so the monitor works on what the policy hook sees: the call's
arguments and the agent-facing result. Results come as MCP `CallToolResult` JSON; the tool's own
payload is `structuredContent` when present, otherwise the JSON (or plain text) of the text items.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from rippleback.gateway.policy import CallView, ResultView

from .model import is_ref


@dataclass(frozen=True, slots=True)
class SeenRecord:
    """A record value the monitor saw, with its version when the result named one."""

    key: str
    table: str
    value: Mapping[str, Any]
    version: str | None


def table_of(key: str) -> str:
    return key.split(":", 1)[0] if ":" in key else ""


def key_id(key: str) -> str:
    return key.split(":", 1)[1] if ":" in key else key


def payload_of(result: ResultView) -> object:
    """The tool's own payload: a dict, a list, a string, or None."""
    raw = result.result
    structured = raw.get("structuredContent")
    if structured is not None:
        return _without_meta(structured)
    texts = [
        str(item.get("text", ""))
        for item in raw.get("content", []) or []
        if isinstance(item, Mapping) and item.get("type") == "text"
    ]
    if not texts:
        return None
    joined = "\n".join(texts)
    try:
        return _without_meta(json.loads(joined))
    except ValueError:
        return joined


def _without_meta(value: object) -> object:
    if isinstance(value, Mapping) and "_meta" in value:
        return {k: v for k, v in value.items() if k != "_meta"}
    return value


def strings(value: object, path: str = "") -> Iterator[tuple[str, str]]:
    """Every string inside a JSON value, with a dotted path."""
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, Mapping):
        for name, item in value.items():
            yield from strings(item, f"{path}.{name}" if path else str(name))
    elif isinstance(value, list | tuple):
        for index, item in enumerate(value):
            yield from strings(item, f"{path}[{index}]")


def _version(value: object) -> str | None:
    return value if is_ref(value) else None


def _record(key: str, entry: Mapping[str, Any], version: object) -> SeenRecord | None:
    record = entry.get("record", entry)
    if not isinstance(record, Mapping):
        return None
    # Two result shapes exist: {"record": value, "version"} and {"record": {key, value, version}}.
    inner = record.get("value")
    if isinstance(inner, Mapping) and ("version" in record or "key" in record):
        key = str(record.get("key", key))
        version = record.get("version", version)
        record = inner
    if not key or not record:
        return None
    return SeenRecord(key, table_of(key), dict(record), _version(version))


def records_in(call: CallView, result: ResultView) -> list[SeenRecord]:
    """Records a store result returned or committed, keyed by record key."""
    payload = payload_of(result)
    if result.is_error or not isinstance(payload, Mapping):
        return []
    args = call.arguments
    seen: list[SeenRecord] = []
    if isinstance(payload.get("records"), list):
        for entry in payload["records"]:
            if isinstance(entry, Mapping):
                record = _record(str(entry.get("key", "")), entry, entry.get("version"))
                if record is not None:
                    seen.append(record)
        return seen
    if "record" not in payload:
        return seen
    key = str(payload.get("key") or args.get("key") or "")
    if call.tool == "memory.get" and key and not key.startswith("memory:"):
        key = f"memory:{key}"
    record = _record(key, payload, payload.get("version") or _single_version(result))
    if record is not None:
        seen.append(record)
    return seen


def _single_version(result: ResultView) -> str | None:
    versions = [
        v
        for event in result.events
        if event.kind in ("read", "write")
        for v in (
            event.payload.get("versions", [])
            if event.kind == "read"
            else [event.payload.get("version")]
        )
    ]
    return versions[0] if len(versions) == 1 and is_ref(versions[0]) else None


def amount_minor(arguments: Mapping[str, Any]) -> int | None:
    amount = arguments.get("amount")
    if isinstance(amount, Mapping):
        amount = amount.get("amount_minor")
    if isinstance(amount, bool) or not isinstance(amount, int):
        return None
    return amount


def written_table(call: CallView) -> str | None:
    """The business table a write tool targets, or None for other tools."""
    args = call.arguments
    if call.tool == "store.create":
        return str(args.get("table", ""))
    if call.tool in ("store.write", "store.delete"):
        return table_of(str(args.get("key", "")))
    if call.tool == "memory.put":
        return "memory"
    return None


def touched_keys(call: CallView) -> list[str]:
    """Record keys a call names in its arguments."""
    args = call.arguments
    keys = [str(args["key"])] if isinstance(args.get("key"), str) else []
    many = args.get("keys")
    if isinstance(many, list):
        keys += [str(k) for k in many]
    return keys
