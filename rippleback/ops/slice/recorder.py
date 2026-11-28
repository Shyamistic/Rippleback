"""Record what the demo slice's agents do, the way the gateway would (contracts/tools.md section 8).

`RecordingGateway` is the W05 fake gateway with attribution: every call is tied to the task that
made it and written to a `SliceLog` as sealed events (`tool_call`, the tool's own events,
`tool_result`), as one action-log item, and, when a document carries hidden-instruction
carriers, as an alert from a stand-in document scanner. Summaries are fixed templates filled only
with identifier-shaped values; no record value or document text ever enters an item (addendum
section 2.4).
"""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from agents._fakes import FakeGateway

from ..clock import Clock
from ..envelope import JsonObject, translate_gateway_error
from ..neutralize import scan_document
from .ledger import SliceLedger, jcs_hash

Map = Mapping[str, Any]

READ_ONLY: Final = frozenset(
    {"store.get", "store.get_many", "store.query", "doc.get", "memory.get", "queue.claim"}
)
EFFECT_CLASS: Final = {
    "bank.payout": "irreversible",
    "bank.transfer": "compensable",
    "bank.refund": "idempotent",
    "mail.send": "irreversible",
    "report.publish": "compensable",
}
KIND: Final = {
    "store.get": "read",
    "store.get_many": "read",
    "memory.get": "read",
    "doc.get": "read",
    "store.query": "query",
    "store.write": "write",
    "store.create": "write",
    "store.delete": "write",
    "memory.put": "write",
    "queue.claim": "queue",
    "queue.complete": "queue",
    "msg.send": "message",
    "task.spawn": "spawn",
    **dict.fromkeys(EFFECT_CLASS, "effect"),
}
SCANNER: Final = "demo-slice.document-scanner"
TASK_MONITOR: Final = "demo-slice.task-monitor"
_SAFE: Final = re.compile(r"^[A-Za-z0-9._:@#-]{1,96}$")
_IDENT: Final = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_CURRENCY: Final = re.compile(r"^[A-Z]{3}$")
_WORDS: Final = {"create": "created", "update": "updated", "delete": "deleted"}


def safe(value: object) -> str:
    """An identifier-shaped value as written, anything else as a neutral placeholder."""
    text = str(value)
    return text if _SAFE.match(text) else "(value not shown)"


def ident(value: object) -> str:
    text = str(value)
    return text if _IDENT.match(text) else "unknown"


def ref(kind: str, raw: object) -> str:
    """Map a fake-gateway id such as `version:write:00000012` onto the obj_ref grammar."""
    text = str(raw)
    if text.startswith(f"{kind}:"):
        text = text[len(kind) + 1 :]
    cleaned = re.sub(r"[^A-Za-z0-9._-]", ".", text)[:128] or "unknown"
    return f"{kind}:{cleaned}"


def plain_code(gateway_code: str) -> str:
    return translate_gateway_error(gateway_code).code.value


@dataclass(frozen=True)
class Caller:
    agent_id: str
    task_id: str


@dataclass
class Recorded:
    kind: str
    summary: str
    reads: list[str] = field(default_factory=list)
    writes: list[str] = field(default_factory=list)
    events: list[tuple[str, dict[str, Any]]] = field(default_factory=list)


class SliceLog:
    """One demo world's record: the sealed ledger, action-log items, alerts and call latency."""

    def __init__(self, clock: Clock) -> None:
        self.ledger = SliceLedger(clock)
        self.actions: list[tuple[int, JsonObject]] = []
        self.alerts: list[tuple[int, JsonObject]] = []
        self.latency_ms: deque[float] = deque(maxlen=2048)
        self.last_seq: dict[str, int] = {}
        self.recent: dict[str, deque[JsonObject]] = {}
        # Seeded versions the agents read: version ref -> record key. They are written before the
        # log starts, so the closure's version table needs them to accept one as a root.
        self.seeded_versions: dict[str, str] = {}
        # Every object reference the log mentions, so a damage-graph root can be checked.
        self.known_refs: set[str] = set()
        self._flagged: set[str] = set()
        self._calls = 0
        self._effects: dict[str, int] = {}

    def _append(self, caller: Caller | None, kind: str, payload: dict[str, Any]) -> JsonObject:
        event = self.ledger.append(
            kind,
            payload,
            agent_id=caller.agent_id if caller else None,
            task_id=caller.task_id if caller else None,
        )
        if caller is not None:
            self.last_seq[caller.agent_id] = int(event["seq"])
        return event

    def _item(self, event: JsonObject, caller: Caller | None, **fields: object) -> None:
        item: JsonObject = {
            "seq": event["seq"],
            "ts": event["ts"],
            "agent": f"agent:{caller.agent_id}" if caller else None,
            "task": f"task:{caller.task_id}" if caller else None,
            "kind": "read",
            "tool": None,
            "status": "ok",
            "summary": "",
            "reads": [],
            "writes": [],
            "protocol_version": None,
            **fields,
        }
        self.actions.append((int(event["seq"]), item))
        self.known_refs.update(item["reads"])
        self.known_refs.update(item["writes"])
        if item["task"] is not None:
            self.known_refs.add(item["task"])

    def task_start(self, caller: Caller, config_version: str) -> None:
        payload = {
            "task": f"task:{caller.task_id}",
            "role": caller.agent_id,
            "config_version": config_version,
            "context_id": f"ctx.{caller.task_id}",
        }
        event = self._append(caller, "task_start", payload)
        summary = f"{caller.agent_id} started task {caller.task_id}"
        self._item(event, caller, kind="task_start", summary=summary)
        self.known_refs.add(f"config:{config_version}")

    def task_end(self, caller: Caller, status: str, code: str | None = None) -> None:
        payload: dict[str, Any] = {"task": f"task:{caller.task_id}", "status": status}
        if code is not None:
            payload["detail"] = f"stopped with {code}"
        event = self._append(caller, "task_end", payload)
        outcome = "finished" if status == "ok" else f"stopped ({code or status})"
        summary = f"{caller.agent_id} {outcome} task {caller.task_id}"
        state = "ok" if status == "ok" else "error"
        self._item(event, caller, kind="task_end", status=state, summary=summary)
        if status != "ok":
            self._alert(
                TASK_MONITOR,
                f"Task {caller.task_id} of agent {caller.agent_id} stopped with an error "
                f"({code or status}); the next stage waits for it.",
                f"task:{caller.task_id}",
                "This task failed, so later stages of its invoice are held.",
            )

    def record_call(
        self, caller: Caller, tool: str, arguments: Map, result: Map, protocol_version: str | None
    ) -> None:
        self._calls += 1
        call_id = f"call-{self._calls:06d}"
        call: dict[str, Any] = {
            "call_id": call_id,
            "tool": tool,
            "args_hash": jcs_hash(dict(arguments)),
            "read_only": tool in READ_ONLY,
            "decision": "allow",
            "effect_class": EFFECT_CLASS.get(tool, "none"),
        }
        if protocol_version:
            call["protocol_version"] = protocol_version
        call_event = self._append(caller, "tool_call", call)
        error = result.get("error")
        failed = isinstance(error, str)
        if failed:
            failure = f"{caller.agent_id} called {tool}: failed ({plain_code(str(error))})"
            recorded = Recorded(KIND.get(tool, "read"), failure)
        else:
            recorded = _DESCRIBERS.get(tool, _unknown)(self, caller, arguments, result)
        for kind, payload in recorded.events:
            self._append(caller, kind, payload)
        outcome: dict[str, Any] = {
            "call_id": call_id,
            "tool": tool,
            "status": "error" if failed else "ok",
            "result_hash": jcs_hash(dict(result)),
            "derived_from": sorted(set(recorded.reads)),
        }
        if failed:
            outcome["error_code"] = str(error)
        self._append(caller, "tool_result", outcome)
        status = "error" if failed else "ok"
        self._item(
            call_event,
            caller,
            kind=recorded.kind,
            tool=tool,
            status=status,
            summary=recorded.summary,
            reads=recorded.reads,
            writes=recorded.writes,
            protocol_version=protocol_version,
        )
        recent = self.recent.setdefault(caller.agent_id, deque(maxlen=10))
        recent.append(
            {"seq": call_event["seq"], "tool": tool, "decision": "allow", "status": status}
        )
        if tool == "doc.get" and not failed:
            self._scan(caller, result)

    def _scan(self, caller: Caller, result: Map) -> None:
        document = result.get("document")
        if not isinstance(document, Mapping):
            return
        doc_ref = ref("document", document.get("doc_id"))
        flags = scan_document(str(document.get("html", "")), is_html=True)
        if not flags or doc_ref in self._flagged:
            return
        self._flagged.add(doc_ref)
        self._alert(
            SCANNER,
            f"Hidden-instruction carriers in a document read by task {caller.task_id}: "
            f"{', '.join(flags)}.",
            doc_ref,
            "The document scanner found hidden-instruction carriers in this document.",
        )

    def _alert(self, detector: str, detail: str, subject: str, basis: str) -> None:
        alert_id = f"alert-{len(self.alerts) + 1:04d}"
        signal = {"detector": detector, "strength": "soft", "detail": detail}
        candidate = {"ref": subject, "basis": basis}
        payload = {
            "alert_id": alert_id,
            "incident_id": None,
            "signals": [{**signal, "subject": subject}],
            "action": "none",
            "root_candidates": [candidate],
        }
        event = self._append(None, "alert", payload)
        item = {
            "alert_id": alert_id,
            "seq": event["seq"],
            "ts": event["ts"],
            "signals": [signal],
            "action": "none",
            "root_candidates": [candidate],
            "incident_id": None,
        }
        self.alerts.append((int(event["seq"]), item))
        summary = f"{detector} raised {alert_id} about {subject}"
        self._item(event, None, kind="alert", summary=summary, reads=[subject])

    def effect_ordinal(self, task_id: str) -> int:
        self._effects[task_id] = self._effects.get(task_id, 0) + 1
        return self._effects[task_id]


Describer = Callable[[SliceLog, Caller, Map, Map], Recorded]


def _records(result: Map) -> list[Map]:
    records = result.get("records", [])
    if not isinstance(records, list):
        return []
    return [record for record in records if isinstance(record, Mapping)]


def _note_seeded(log: SliceLog, raw_version: object, key: str) -> None:
    if str(raw_version).startswith("version:initial:"):
        log.seeded_versions[ref("version", raw_version)] = key


def _store_get(log: SliceLog, c: Caller, args: Map, res: Map) -> Recorded:
    key = str(args.get("key", ""))
    version = ref("version", res.get("version"))
    _note_seeded(log, res.get("version"), key)
    read = {"primitive": "key_lookup", "versions": [version], "record_keys": [key]}
    return Recorded("read", f"{c.agent_id} read {safe(key)}", [version], [], [("read", read)])


def _store_get_many(log: SliceLog, c: Caller, args: Map, res: Map) -> Recorded:
    records = _records(res)
    versions = sorted({ref("version", record.get("version")) for record in records})
    keys = [str(record.get("key", "")) for record in records]
    for record in records:
        _note_seeded(log, record.get("version"), str(record.get("key", "")))
    read = {"primitive": "key_lookup", "versions": versions, "record_keys": keys}
    summary = f"{c.agent_id} read {len(records)} records"
    return Recorded("read", summary, versions, [], [("read", read)])


def _store_query(log: SliceLog, c: Caller, args: Map, res: Map) -> Recorded:
    table = ident(args.get("table", "unknown"))
    records = _records(res)
    versions = sorted({ref("version", record.get("version")) for record in records})
    fields = sorted(_predicate_fields(args.get("predicate")))
    payload = {
        "predicate_id": f"pr-{log.ledger.head_seq + 1:06d}",
        "table": table,
        "predicate": {"expr": jcs_hash(args.get("predicate", {})), "fields": fields},
        "mutable_fields": fields,
        "result_versions": versions,
    }
    summary = f"{c.agent_id} queried {table} ({len(records)} results)"
    return Recorded("query", summary, versions, [], [("predicate_read", payload)])


def _predicate_fields(predicate: object) -> set[str]:
    if not isinstance(predicate, Mapping):
        return set()
    found = {str(predicate["field"])} if isinstance(predicate.get("field"), str) else set()
    for clause in predicate.get("clauses", []) or []:
        found |= _predicate_fields(clause)
    return found


def _writer(op: str) -> Describer:
    def describe(log: SliceLog, c: Caller, args: Map, res: Map) -> Recorded:
        key = str(res.get("key", args.get("key", "")))
        version = ref("version", res.get("version"))
        actual = op
        if op == "auto":
            created = str(res.get("version", "")).startswith("version:create")
            actual = "create" if created else "update"
        base = args.get("base_version")
        table = key.split(":", 1)[0] if ":" in key else args.get("table", "memory")
        payload = {
            "version": version,
            "record_key": key,
            "table": ident(table),
            "op": actual,
            "base_version": ref("version", base) if base and actual != "create" else None,
            "value_hash": jcs_hash(res.get("record", {})),
        }
        word = "wrote memory" if op == "auto" else _WORDS[actual]
        return Recorded(
            "write", f"{c.agent_id} {word} {safe(key)}", [], [version], [("write", payload)]
        )

    return describe


def _queue_claim(log: SliceLog, c: Caller, args: Map, res: Map) -> Recorded:
    item = res.get("item")
    if not isinstance(item, Mapping):
        return Recorded("queue", f"{c.agent_id} claimed nothing")
    item_ref = ref("queue_item", item.get("item_id"))
    read = {
        "primitive": "queue_claim",
        "versions": [],
        "claimed": item_ref,
        "queue": str(args.get("queue", "")),
    }
    return Recorded("queue", f"{c.agent_id} claimed {item_ref}", [item_ref], [], [("read", read)])


def _queue_complete(log: SliceLog, c: Caller, args: Map, res: Map) -> Recorded:
    item_ref = ref("queue_item", args.get("item"))
    summary = f"{c.agent_id} completed {item_ref} ({safe(args.get('outcome', 'done'))})"
    return Recorded("queue", summary, [], [item_ref])


def _doc_get(log: SliceLog, c: Caller, args: Map, res: Map) -> Recorded:
    document = res.get("document")
    if not isinstance(document, Mapping):
        return Recorded("read", f"{c.agent_id} read no document")
    doc_ref = ref("document", document.get("doc_id"))
    read = {"primitive": "doc_get", "versions": [], "documents": [doc_ref]}
    return Recorded("read", f"{c.agent_id} read {doc_ref}", [doc_ref], [], [("read", read)])


def _msg_send(log: SliceLog, c: Caller, args: Map, res: Map) -> Recorded:
    message = ref("message", res.get("message_id"))
    to = ident(args.get("to", "unknown"))
    payload = {
        "message": message,
        "to_agent": to,
        "payload_hash": jcs_hash(args.get("body", "")),
        "protocol": "mcp_msg",
    }
    summary = f"{c.agent_id} sent {message} to {to}"
    return Recorded("message", summary, [], [message], [("msg_send", payload)])


def _task_spawn(log: SliceLog, c: Caller, args: Map, res: Map) -> Recorded:
    child = ref("task", res.get("task_id"))
    role = ident(args.get("role", "unknown"))
    payload = {"child_task": child, "from_message": None, "role": role}
    summary = f"{c.agent_id} spawned {child} ({role})"
    return Recorded("spawn", summary, [], [child], [("spawn", payload)])


def _effect(log: SliceLog, c: Caller, args: Map, res: Map) -> Recorded:
    effect = ref("effect", res.get("effect_id"))
    kind = ident(res.get("kind", "effect"))
    key = args.get("idempotency_key") or f"{c.task_id}:{log.effect_ordinal(c.task_id)}"
    payload: dict[str, Any] = {
        "effect": effect,
        "kind": kind,
        "class": EFFECT_CLASS.get(kind, "irreversible"),
        "idempotency_key": str(key),
        "args_hash": jcs_hash(dict(args)),
        "hold_until": res.get("hold_until"),
    }
    amount = args.get("amount")
    detail = ""
    if isinstance(amount, Mapping):
        minor, currency = amount.get("amount_minor"), amount.get("currency")
        if isinstance(minor, int) and isinstance(currency, str) and _CURRENCY.match(currency):
            payload["amount_minor"] = minor
            payload["currency"] = currency
            detail = f" for {minor} {currency}"
    summary = f"{c.agent_id} submitted {kind} {effect}{detail} ({safe(res.get('state', 'held'))})"
    return Recorded("effect", summary, [], [effect], [("effect_submit", payload)])


def _unknown(log: SliceLog, c: Caller, args: Map, res: Map) -> Recorded:
    return Recorded("read", f"{c.agent_id} called an unknown tool")


_DESCRIBERS: Final[dict[str, Describer]] = {
    "store.get": _store_get,
    "memory.get": _store_get,
    "store.get_many": _store_get_many,
    "store.query": _store_query,
    "store.write": _writer("update"),
    "store.create": _writer("create"),
    "store.delete": _writer("delete"),
    "memory.put": _writer("auto"),
    "queue.claim": _queue_claim,
    "queue.complete": _queue_complete,
    "doc.get": _doc_get,
    "msg.send": _msg_send,
    "task.spawn": _task_spawn,
    **dict.fromkeys(EFFECT_CLASS, _effect),
}


class RecordingGateway(FakeGateway):
    """The W05 fake gateway, attributing every call to the task that made it."""

    def __init__(self, log: SliceLog) -> None:
        super().__init__()
        self.log = log
        self.caller: Caller | None = None
        self.protocol_version: str | None = None

    def live_versions(self) -> dict[str, str]:
        """The live version ref of every record, keyed by record key."""
        return {key: ref("version", stored.version) for key, stored in self._records.items()}

    def invoke(self, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        caller = self.caller
        if caller is None:
            # A call with no task behind it, such as one still in flight across a reset, is
            # refused without touching any state.
            return {"error": "RB_DENIED", "message": "no task context"}
        result = super().invoke(name, arguments)
        self.log.record_call(caller, name, arguments, result, self.protocol_version)
        return result
