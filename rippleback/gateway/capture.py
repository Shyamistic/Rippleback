"""Read and write capture from tool results, and stripping before results reach agents.

contracts/tools.md section 2 and plan section 3.4. A trusted Rippleback tool server returns, in the
result's `_meta.rippleback`:

    reads         every version or document returned to the task (contract)
    writes        every committed version (contract)
    predicate_id  for store.query (contract)
    claimed       the single item a queue.claim handed out (contract)
    effects       effects submitted (contract)
    events        the call's own events, in order, as {"kind", "payload"} with the payloads of
                  events.schema.json (W03 extension: the summary lists above cannot carry the
                  fields a write or predicate_read event needs; raised with the contract owner)

The gateway validates the block, fills the events the contract makes the gateway's job (a
`msg_deliver` after a claimed message; a `read` for listed refs no event covers), strips the block
and returns the tool's own payload. A result from an untrusted server never has its block trusted:
the whole result becomes a content-addressed document the task read (plan section 3.4).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Final, cast

import mcp_types as types

from . import events
from .canonical import CanonicalizationFailed, canonical_json, sha256_hex
from .errors import error_code_of
from .policy import INPUT_KINDS, OUTPUT_KINDS, Signal, Strength, ToolEvent, ToolEventKind
from .registry import CONTRACT_TOOLS, EffectClass, ToolEntry
from .schema import payload_errors

META_KEY: Final = "rippleback"
SERVER_INFO_KEY: Final = "io.modelcontextprotocol/serverInfo"
UPSTREAM_EVENT_KINDS: Final[frozenset[str]] = frozenset(
    {"read", "predicate_read", "write", "msg_send", "msg_deliver", "effect_submit", "spawn"}
)
OBJ_REF: Final = re.compile(
    r"^(version|document|message|effect|task|config|queue_item):[A-Za-z0-9._-]{1,128}$"
)
DETECTOR: Final = "gateway.capture"


@dataclass(frozen=True, slots=True)
class Caller:
    agent_id: str
    task_id: str
    call_id: str


@dataclass(frozen=True, slots=True)
class Capture:
    """What a tool result means for the ledger and what the agent receives."""

    result: types.CallToolResult
    result_json: dict[str, Any]
    result_hash: str
    events: tuple[ToolEvent, ...]
    derived_from: tuple[str, ...]
    error_code: str | None
    signals: tuple[Signal, ...] = ()
    fatal: str | None = None
    document: bytes | None = field(default=None, repr=False)

    @property
    def is_error(self) -> bool:
        return self.result.is_error


def result_json(result: types.CallToolResult) -> dict[str, Any]:
    return result.model_dump(by_alias=True, mode="json", exclude_none=True)


def stable_hash(value: object) -> str:
    """JCS hash, falling back to sorted `json.dumps` for values outside the JCS domain."""
    try:
        return sha256_hex(canonical_json(value))
    except CanonicalizationFailed:
        text = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
        return sha256_hex(text.encode("utf-8"))


def strip(result: types.CallToolResult) -> types.CallToolResult:
    """Remove Rippleback metadata, and the tool server's own identity stamp, from a result."""
    meta = result.meta
    if not meta or (META_KEY not in meta and SERVER_INFO_KEY not in meta):
        return result
    kept = {key: value for key, value in meta.items() if key not in (META_KEY, SERVER_INFO_KEY)}
    return result.model_copy(update={"meta": kept or None})


def _soft(detail: str, subject: str | None = None) -> Signal:
    return Signal(DETECTOR, Strength.SOFT, detail, subject)


def _refs(value: object, name: str, problems: list[str]) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(
        isinstance(v, str) and OBJ_REF.match(v) for v in value
    ):
        problems.append(f"{name} must be a list of object references")
        return []
    return list(dict.fromkeys(cast(list[str], value)))


def _parse_events(value: object, problems: list[str]) -> list[ToolEvent]:
    if value is None:
        return []
    if not isinstance(value, list):
        problems.append("events must be a list")
        return []
    parsed: list[ToolEvent] = []
    for index, item in enumerate(value):
        kind = item.get("kind") if isinstance(item, dict) else None
        payload = item.get("payload") if isinstance(item, dict) else None
        if kind not in UPSTREAM_EVENT_KINDS or not isinstance(payload, dict):
            problems.append(f"events[{index}] is not a tool event")
            continue
        errors = payload_errors(cast(str, kind), payload)
        if errors:
            problems.append(f"events[{index}] ({kind}): {errors[0]}")
            continue
        parsed.append(ToolEvent(cast(ToolEventKind, kind), payload))
    return parsed


def _input_refs(event: ToolEvent) -> list[str]:
    p = event.payload
    if event.kind == "read":
        claimed = [p["claimed"]] if "claimed" in p else []
        return [*p.get("versions", []), *p.get("documents", []), *claimed]
    if event.kind == "predicate_read":
        return list(p.get("result_versions", []))
    if event.kind == "msg_deliver":
        return [p["message"]]
    return []


def _output_refs(event: ToolEvent) -> list[str]:
    key = {"write": "version", "effect_submit": "effect", "msg_send": "message"}.get(event.kind)
    return [event.payload[key]] if key else []


def _with_deliveries(evts: list[ToolEvent], caller: Caller, problems: list[str]) -> list[ToolEvent]:
    """Check upstream deliveries name the caller, and add the deliveries the gateway owes."""
    delivered = {e.payload["message"] for e in evts if e.kind == "msg_deliver"}
    for event in evts:
        if event.kind == "msg_deliver" and (
            event.payload["to_task"] != f"task:{caller.task_id}"
            or event.payload["to_agent"] != caller.agent_id
        ):
            problems.append("msg_deliver names a task other than the caller")
    out: list[ToolEvent] = []
    for event in evts:
        out.append(event)
        claimed = event.payload.get("claimed", "") if event.kind == "read" else ""
        if claimed.startswith("message:") and claimed not in delivered:
            payload = events.msg_deliver(
                message=claimed, task_id=caller.task_id, agent_id=caller.agent_id
            )
            out.append(ToolEvent("msg_deliver", payload))
            delivered.add(claimed)
    return out


def _synthesized_reads(
    meta_reads: Iterable[str],
    claimed: str | None,
    evts: list[ToolEvent],
    entry: ToolEntry,
    arguments: Mapping[str, Any],
) -> list[ToolEvent]:
    """Read events for refs the block lists but no event covers. Over-approximation is sound."""
    covered = {ref for event in evts if event.kind in INPUT_KINDS for ref in _input_refs(event)}
    added: list[ToolEvent] = []
    if claimed is not None and claimed not in covered:
        versions = [claimed] if claimed.startswith("version:") else []
        queue = str(arguments.get("queue", ""))
        payload = events.read(
            primitive="queue_claim", versions=versions, claimed=claimed, queue=queue
        )
        added.append(ToolEvent("read", payload))
        covered.add(claimed)
    rest = [ref for ref in meta_reads if ref not in covered]
    if rest:
        versions = [ref for ref in rest if ref.startswith("version:")]
        documents = [ref for ref in rest if not ref.startswith("version:")]
        primitive = entry.tool_class.read_primitive
        if primitive in (None, "queue_claim"):
            primitive = "key_lookup" if versions else "doc_get"
        added.append(
            ToolEvent(
                "read", events.read(primitive=primitive, versions=versions, documents=documents)
            )
        )
    return added


def _finish(
    result: types.CallToolResult,
    evts: list[ToolEvent],
    signals: list[Signal],
    fatal: str | None,
    document: bytes | None = None,
) -> Capture:
    stripped = strip(result)
    as_json = result_json(stripped)
    derived = [ref for event in evts if event.kind in INPUT_KINDS for ref in _input_refs(event)]
    code = error_code_of(stripped) if stripped.is_error else None
    return Capture(
        result=stripped,
        result_json=as_json,
        result_hash=stable_hash(as_json),
        events=tuple(evts),
        derived_from=tuple(dict.fromkeys(derived)),
        error_code=code,
        signals=tuple(signals),
        fatal=fatal,
        document=document,
    )


def capture_trusted(
    result: types.CallToolResult,
    entry: ToolEntry,
    caller: Caller,
    arguments: Mapping[str, Any],
    mint_effect: Callable[[str], str],
) -> Capture:
    """Capture from a trusted Rippleback tool server.

    `fatal` is set when the block is missing on a contract tool or malformed: the gateway then
    fails the call closed rather than hand the agent a result whose reads it cannot record.
    """
    block = (result.meta or {}).get(META_KEY)
    if block is None:
        if result.is_error:
            return _finish(result, [], [], None)
        if entry.name in CONTRACT_TOOLS:
            return _finish(result, [], [], f"{entry.name} returned no Rippleback metadata")
        return capture_untrusted(result, entry, caller, arguments, mint_effect, trusted=True)
    problems: list[str] = []
    if not isinstance(block, dict):
        return _finish(result, [], [], "Rippleback metadata is not an object")
    reads = _refs(block.get("reads"), "reads", problems)
    writes = _refs(block.get("writes"), "writes", problems)
    effects = _refs(block.get("effects"), "effects", problems)
    claimed_raw = block.get("claimed")
    claimed = claimed_raw if isinstance(claimed_raw, str) and OBJ_REF.match(claimed_raw) else None
    if claimed_raw is not None and claimed is None:
        problems.append("claimed must be an object reference")
    evts = _parse_events(block.get("events"), problems)
    signals: list[Signal] = []
    if result.is_error:
        dropped = [e for e in evts if e.kind in OUTPUT_KINDS]
        if dropped:
            signals.append(_soft("error result reported outputs; they were not recorded"))
        evts = [e for e in evts if e.kind in INPUT_KINDS]
        writes, effects = [], []
    evts = _synthesized_reads(reads, claimed, evts, entry, arguments) + evts
    evts = _with_deliveries(evts, caller, problems)
    produced = {ref for event in evts for ref in _output_refs(event)}
    for ref in [*writes, *effects]:
        if ref not in produced:
            signals.append(_soft("listed output has no event", ref))
    if block.get("predicate_id") is not None and not any(e.kind == "predicate_read" for e in evts):
        signals.append(_soft("predicate_id without a predicate_read event"))
    fatal = "; ".join(problems) if problems else None
    return _finish(result, evts, signals, fatal)


def capture_untrusted(
    result: types.CallToolResult,
    entry: ToolEntry,
    caller: Caller,
    arguments: Mapping[str, Any],
    mint_effect: Callable[[str], str],
    *,
    trusted: bool = False,
) -> Capture:
    """Plan section 3.4 fallback: the result is a document the task read; the call is an effect.

    A call whose class is `none` (an operator classified it read-only) records no effect.
    """
    signals: list[Signal] = []
    if not trusted and META_KEY in (result.meta or {}):
        signals.append(_soft("untrusted tool server sent Rippleback metadata; ignored"))
    stripped = strip(result)
    document = canonical_or_sorted(result_json(stripped))
    doc_ref = f"document:{sha256_hex(document)}"
    evts = [ToolEvent("read", events.read(primitive="doc_get", documents=[doc_ref]))]
    effect_class = entry.tool_class.effect_class
    if not stripped.is_error and effect_class is not EffectClass.NONE:
        effect = f"effect:{mint_effect('eff')}"
        submit = events.effect_submit(
            effect=effect,
            kind=entry.name,
            effect_class=effect_class.value,
            idempotency_key=caller.call_id,
            args_hash=stable_hash(dict(arguments)),
        )
        evts.append(ToolEvent("effect_submit", submit))
        evts.append(
            ToolEvent("effect_release", events.effect_release(effect=effect, outcome="executed"))
        )
    return _finish(stripped, evts, signals, None, document)


def canonical_or_sorted(value: object) -> bytes:
    try:
        return canonical_json(value)
    except CanonicalizationFailed:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
