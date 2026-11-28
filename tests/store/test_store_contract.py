"""Store contract tests that every backend must pass: tools.md section 4, D00-42, D00-56, D00-57."""

from __future__ import annotations

from typing import Any

import pytest

from rippleback.store import StoreError, replay_versions
from tests.store.storehelp import (
    BACKENDS,
    assert_schema_valid,
    bodies,
    forward_references,
    open_store,
)

INVOICE = {"invoice_number": "INV-1", "vendor_id": "V1", "status": "approved", "amount": 10}


def invoice(number: str, status: str = "approved", vendor: str = "V1") -> dict[str, Any]:
    return {"invoice_number": number, "vendor_id": vendor, "status": status, "amount": 10}


def error_of(call: Any, *args: Any) -> StoreError:
    with pytest.raises(StoreError) as caught:
        call(*args)
    return caught.value


@pytest.mark.parametrize("backend", BACKENDS)
def test_create_get_write_chain_and_conflict(backend: str) -> None:
    with open_store(backend) as store:
        created = store.create("invoice", dict(INVOICE))
        assert created["key"] == "invoice:INV-1"
        assert created["_meta"]["rippleback"]["writes"] == [created["version"]]
        assert error_of(store.create, "invoice", dict(INVOICE)).code == "RB_CONFLICT"

        got = store.get("invoice:INV-1")
        assert got["version"] == created["version"]
        assert got["_meta"]["rippleback"]["reads"] == [created["version"]]

        updated = store.write("invoice:INV-1", created["version"], {**INVOICE, "status": "paid"})
        assert updated["_meta"]["rippleback"]["reads"] == [created["version"]]
        assert updated["_meta"]["rippleback"]["writes"] == [updated["version"]]

        stale = error_of(store.write, "invoice:INV-1", created["version"], {**INVOICE, "amount": 1})
        assert stale.code == "RB_CONFLICT"
        assert stale.derived_from == [updated["version"]]
        assert store.get("invoice:INV-1")["record"]["status"] == "paid"

        assert (
            error_of(
                store.write, "invoice:INV-1", updated["version"], {**INVOICE, "vendor_id": "V9"}
            ).code
            == "RB_INVALID"
        )
        assert error_of(store.write, "invoice:NOPE", "version:x", INVOICE).code == "RB_NOT_FOUND"


@pytest.mark.parametrize("backend", BACKENDS)
def test_delete_leaves_a_tombstone_and_a_later_create_revives_the_key(backend: str) -> None:
    with open_store(backend) as store:
        created = store.create("invoice", dict(INVOICE))
        deleted = store.delete("invoice:INV-1", created["version"])
        assert error_of(store.delete, "invoice:INV-1", created["version"]).derived_from == [
            deleted["version"]
        ]

        missing = error_of(store.get, "invoice:INV-1")
        assert missing.code == "RB_NOT_FOUND"
        assert missing.derived_from == [deleted["version"]]
        never = error_of(store.get, "invoice:NEVER")
        assert never.derived_from == []

        history = store.versions("invoice:INV-1")
        assert [v.value is None for v in history] == [False, True]
        assert history[1].previous == created["version"]
        assert store.query("invoice")["records"] == []

        revived = store.create("invoice", dict(INVOICE))
        assert store.get("invoice:INV-1")["version"] == revived["version"]
        assert_schema_valid(store)


@pytest.mark.parametrize("backend", BACKENDS)
def test_read_of_tombstone_and_missing_key_are_logged_with_their_keys(backend: str) -> None:
    with open_store(backend) as store:
        a = store.create("invoice", invoice("A"))
        deleted = store.delete("invoice:A", a["version"])
        error_of(store.get, "invoice:A")
        error_of(store.get, "invoice:NEVER")
        reads = [b["payload"] for b in bodies(store) if b["kind"] == "read"]
        assert reads[0] == {
            "primitive": "key_lookup",
            "record_keys": ["invoice:A"],
            "versions": [deleted["version"]],
        }
        assert reads[1] == {
            "primitive": "key_lookup",
            "record_keys": ["invoice:NEVER"],
            "versions": [],
        }


@pytest.mark.parametrize("backend", BACKENDS)
def test_predicate_read_logs_the_full_result_set_and_field_names(backend: str) -> None:
    with open_store(backend) as store:
        versions = {
            n: store.create("invoice", invoice(n, vendor="V1" if n < "C" else "V2"))["version"]
            for n in "ABCD"
        }
        store.write("invoice:B", versions["B"], invoice("B", status="paid"))
        predicate = {
            "op": "and",
            "clauses": [
                {"field": "status", "op": "eq", "value": "approved"},
                {"field": "vendor_id", "op": "eq", "value": "V1"},
            ],
        }
        result = store.query("invoice", predicate)
        assert [r["key"] for r in result["records"]] == ["invoice:A"]
        assert store.query("invoice", {"field": "status", "op": "ne", "value": "x"})["records"]

        events = [b for b in bodies(store) if b["kind"] == "predicate_read"]
        payload = events[0]["payload"]
        assert payload["table"] == "invoice"
        assert payload["predicate"]["fields"] == ["status", "vendor_id"]
        assert payload["result_versions"] == [versions["A"]]
        assert payload["predicate_id"] == result["_meta"]["rippleback"]["predicate_id"]
        # Rule R4(a) intersects predicate.fields with mutable_fields: status must be in it, the
        # immutable vendor_id must not be.
        assert "status" in payload["mutable_fields"]
        assert "vendor_id" not in payload["mutable_fields"]
        assert "invoice_number" not in payload["mutable_fields"]
        assert len(events[1]["payload"]["result_versions"]) == 4
        assert_schema_valid(store)


@pytest.mark.parametrize("backend", BACKENDS)
def test_queue_claims_are_fifo_and_each_item_is_handed_out_once(backend: str) -> None:
    with open_store(backend) as store:
        ids = [f"queue_item:q:{n:03d}" for n in (5, 1, 9, 3)]
        store.seed_queue("q", [{"item_id": item, "n": n} for n, item in enumerate(ids)])
        claimed = [store.queue_claim("q")["item"]["item_id"] for _ in ids]
        assert claimed == ids
        assert error_of(store.queue_claim, "q").code == "RB_NOT_FOUND"
        assert error_of(store.queue_complete, "never-claimed", "ok").code == "RB_NOT_FOUND"
        assert store.queue_complete(ids[0], "done")["ok"] is True
        assert error_of(store.queue_complete, ids[0], "done").code == "RB_NOT_FOUND"
        reads = [
            b["payload"] for b in bodies(store) if b["payload"].get("primitive") == "queue_claim"
        ]
        assert [r["claimed"] for r in reads] == [
            "queue_item:q_005",
            "queue_item:q_001",
            "queue_item:q_009",
            "queue_item:q_003",
        ]
        assert_schema_valid(store)


@pytest.mark.parametrize("backend", BACKENDS)
def test_documents_and_memory_are_stored_and_versioned(backend: str) -> None:
    with open_store(backend) as store:
        store.put_document("document:" + "ab" * 32, {"html": "<p>x</p>", "n": 1})
        document = store.doc_get("document:" + "ab" * 32)
        assert document["document"] == {"html": "<p>x</p>", "n": 1}
        assert document["_meta"]["rippleback"]["reads"] == ["document:" + "ab" * 32]
        assert error_of(store.doc_get, "document:missing").code == "RB_NOT_FOUND"

        first = store.memory_put("note", {"a": 1})
        second = store.memory_put("note", {"a": 2})
        assert second["_meta"]["rippleback"]["reads"] == [first["version"]]
        assert store.memory_get("note")["record"] == {"key": "note", "value": {"a": 2}}
        assert error_of(store.memory_get, "other").code == "RB_NOT_FOUND"
        assert_schema_valid(store)


@pytest.mark.parametrize("backend", BACKENDS)
def test_no_read_or_predicate_result_names_a_later_version(backend: str) -> None:
    """D00-56 over a log that interleaves reads, queries, writes, deletes and queue work."""
    with open_store(backend) as store:
        a = store.create("invoice", invoice("A"))
        store.get("invoice:A")
        b = store.create("invoice", invoice("B"))
        store.query("invoice", {"field": "status", "op": "eq", "value": "approved"})
        a2 = store.write("invoice:A", a["version"], invoice("A", status="paid"))
        store.get_many(["invoice:A", "invoice:B", "invoice:C"])
        store.query("invoice")
        store.delete("invoice:B", b["version"])
        store.query("invoice")
        error_of(store.get, "invoice:B")
        store.seed_queue("q", [{"item_id": "i1"}])
        store.queue_claim("q")
        store.queue_complete("i1", "ok")
        store.memory_put("m", {"x": 1})
        store.memory_get("m")
        assert a2["version"] != a["version"]
        assert forward_references(store) == []
        assert_schema_valid(store)
        assert store.ledger.verify_chain().valid  # type: ignore[attr-defined]


@pytest.mark.parametrize("backend", BACKENDS)
def test_read_versions_map_to_record_keys_by_version_id_not_position(backend: str) -> None:
    """D00-57: a missing key makes `versions` shorter than `record_keys`, so zip() would mispair."""
    with open_store(backend) as store:
        a = store.create("invoice", invoice("A"))["version"]
        c = store.create("invoice", invoice("C"))["version"]
        keys = ["invoice:A", "invoice:B", "invoice:C"]
        result = store.get_many(keys)
        assert [r["key"] for r in result["records"]] == ["invoice:A", "invoice:C"]

        read = [b["payload"] for b in bodies(store) if b["kind"] == "read"][-1]
        assert read["record_keys"] == keys
        assert read["versions"] == [a, c]

        key_of = {v.version_id: v.key for v in store.versions()}
        by_id = [key_of[v] for v in read["versions"]]
        assert by_id == ["invoice:A", "invoice:C"]
        assert set(by_id) <= set(read["record_keys"])
        by_position = [pair[1] for pair in zip(read["record_keys"], read["versions"], strict=False)]
        assert by_position != by_id  # positional pairing would put C's version under key B

        query = store.query("invoice")
        assert [key_of[v] for v in query["_meta"]["rippleback"]["reads"]] == [
            r["key"] for r in query["records"]
        ]


@pytest.mark.parametrize("backend", BACKENDS)
def test_replaying_the_version_history_gives_the_live_records(backend: str) -> None:
    with open_store(backend) as store:
        a = store.create("invoice", invoice("A"))
        b = store.create("invoice", invoice("B"))
        store.create("invoice", invoice("C"))
        a2 = store.write("invoice:A", a["version"], invoice("A", status="paid"))
        store.delete("invoice:B", b["version"])
        store.write("invoice:A", a2["version"], invoice("A", status="closed"))
        state = replay_versions(store.versions())
        assert state == {
            "invoice:A": invoice("A", status="closed"),
            "invoice:C": invoice("C"),
        }
