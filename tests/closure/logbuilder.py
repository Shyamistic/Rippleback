"""Build schema-valid event bodies (events.schema.json#/$defs/event_body) with consecutive seq.

Used by the hand-built cases, the brute-force model and the benchmark, so that every log those
tests feed to closure() is a log the contract allows. Hashes are sha256 of a label; timestamps
are a fixed base plus one second per event (no clock reads).
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any

_BASE = datetime(2026, 11, 27, 9, 0, 0, tzinfo=UTC)

# The finance set of tools.md section 4.3 for the tables the tests use.
MUTABLE: dict[str, list[str]] = {
    "invoice": ["status", "amount_minor", "period", "vendor_bank_account_id"],
    "vendor": ["name", "address", "bank_account_id"],
    "vendor_bank_account": ["account_number", "ifsc", "status"],
    "payment": ["status", "amount_minor", "payee_account_id"],
    "report": ["body", "period"],
}


def digest(label: str) -> str:
    return hashlib.sha256(("rippleback-test:" + label).encode()).hexdigest()


class LogBuilder:
    """Appends event bodies; every method returns the new event's seq."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    @property
    def next_seq(self) -> int:
        return len(self.events) + 1

    def _add(self, kind: str, task: str | None, payload: dict[str, Any]) -> int:
        seq = self.next_seq
        ts = (_BASE + timedelta(seconds=seq)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.events.append(
            {
                "seq": seq,
                "ts": ts,
                "agent_id": None if task is None else "agent_" + task,
                "task_id": task,
                "kind": kind,
                "epoch": 0,
                "payload": payload,
            }
        )
        return seq

    def task_start(self, task: str, config: str, parent_message: str | None = None) -> int:
        return self._add(
            "task_start",
            task,
            {
                "task": "task:" + task,
                "role": "worker",
                "config_version": config,
                "context_id": "ctx_" + task,
                "parent_message": parent_message,
                "redo_of": None,
            },
        )

    def task_end(self, task: str, status: str = "ok") -> int:
        return self._add("task_end", task, {"task": "task:" + task, "status": status})

    def read(self, task: str, versions: list[str], record_keys: list[str] | None = None) -> int:
        payload: dict[str, Any] = {"primitive": "key_lookup", "versions": versions}
        if record_keys is not None:
            payload["record_keys"] = record_keys
        return self._add("read", task, payload)

    def memory_get(self, task: str, versions: list[str]) -> int:
        return self._add("read", task, {"primitive": "memory_get", "versions": versions})

    def doc_get(self, task: str, documents: list[str], versions: list[str] | None = None) -> int:
        return self._add(
            "read",
            task,
            {"primitive": "doc_get", "versions": versions or [], "documents": documents},
        )

    def claim(
        self, task: str, item: str, queue: str = "q", versions: list[str] | None = None
    ) -> int:
        return self._add(
            "read",
            task,
            {
                "primitive": "queue_claim",
                "versions": versions or [],
                "queue": queue,
                "claimed": item,
            },
        )

    def query(
        self,
        task: str,
        table: str,
        fields: list[str],
        results: list[str],
        mutable: list[str] | None = None,
    ) -> int:
        return self._add(
            "predicate_read",
            task,
            {
                "predicate_id": f"pr_{self.next_seq}",
                "table": table,
                "predicate": {"expr": " AND ".join(f"{f} = ?" for f in fields), "fields": fields},
                "mutable_fields": MUTABLE.get(table, []) if mutable is None else mutable,
                "result_versions": results,
            },
        )

    def deliver(self, task: str, message: str) -> int:
        return self._add(
            "msg_deliver",
            task,
            {"message": message, "to_task": "task:" + task, "to_agent": "agent_" + task},
        )

    def tool_call(self, task: str, call_id: str) -> int:
        return self._add(
            "tool_call",
            task,
            {
                "call_id": call_id,
                "tool": "ext.lookup",
                "args_hash": digest(call_id),
                "read_only": True,
                "decision": "allow",
            },
        )

    def tool_result(self, task: str, call_id: str, derived_from: list[str]) -> int:
        return self._add(
            "tool_result",
            task,
            {
                "call_id": call_id,
                "tool": "ext.lookup",
                "status": "ok",
                "result_hash": digest("result:" + call_id),
                "derived_from": derived_from,
            },
        )

    def write(
        self,
        task: str,
        version: str,
        record_key: str,
        op: str = "update",
        base: str | None = None,
    ) -> int:
        return self._add(
            "write",
            task,
            {
                "version": version,
                "record_key": record_key,
                "table": record_key.split(":", 1)[0],
                "op": op,
                "base_version": base,
                "value_hash": digest(version),
            },
        )

    def send(self, task: str, message: str, to_agent: str = "agent_next") -> int:
        return self._add(
            "msg_send",
            task,
            {
                "message": message,
                "to_agent": to_agent,
                "payload_hash": digest(message),
                "protocol": "mcp_msg",
            },
        )

    def effect(self, task: str, effect: str, kind: str = "bank.payout") -> int:
        return self._add(
            "effect_submit",
            task,
            {
                "effect": effect,
                "kind": kind,
                "class": "irreversible",
                "idempotency_key": f"{task}:0:{self.next_seq}",
                "args_hash": digest(effect),
                "hold_until": None,
            },
        )

    def release(self, effect: str, outcome: str = "executed") -> int:
        return self._add("effect_release", None, {"effect": effect, "outcome": outcome})

    def spawn(self, task: str, child: str, from_message: str | None = None) -> int:
        return self._add(
            "spawn",
            task,
            {"child_task": "task:" + child, "from_message": from_message, "role": "worker"},
        )

    def config_change(self, config: str, agent: str = "agent_x") -> int:
        return self._add(
            "config_change",
            None,
            {
                "config_version": config,
                "agent_id": agent,
                "prompt_hash": digest("prompt:" + config),
                "model_id": "scripted-1",
                "tools_hash": digest("tools:" + config),
            },
        )
