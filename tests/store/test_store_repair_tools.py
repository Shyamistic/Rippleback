"""The repair tools of the store: restore (with restored_from) and as-of reads."""

from __future__ import annotations

import pytest

from rippleback.store import Store, StoreError


def _store() -> tuple[Store, str, str]:
    store = Store()
    first = store.create_with_key("vendor_bank_account", "vendor_bank_account:VBA1", {"n": "1"})
    second = store.write("vendor_bank_account:VBA1", first["version"], {"n": "2"})
    return store, first["version"], second["version"]


def _last_write(store: Store) -> dict[str, object]:
    return [e for e in store.ledger.events() if e["kind"] == "write"][-1]["payload"]  # type: ignore[index,return-value]


def test_restore_copies_the_source_value_and_logs_restored_from() -> None:
    store, first, second = _store()
    done = store.restore("vendor_bank_account:VBA1", second, first)
    assert not done["noop"]
    assert store.get("vendor_bank_account:VBA1")["record"] == {"n": "1"}
    payload = _last_write(store)
    assert payload["restored_from"] == first and payload["base_version"] == second
    assert payload["op"] == "update"


def test_restore_without_source_is_a_tombstone_and_a_stale_base_conflicts() -> None:
    store, first, second = _store()
    with pytest.raises(StoreError) as conflict:
        store.restore("vendor_bank_account:VBA1", first, None)
    assert conflict.value.code == "RB_CONFLICT"
    store.restore("vendor_bank_account:VBA1", second, None)
    payload = _last_write(store)
    assert payload["op"] == "delete" and payload["restored_from"] is None
    with pytest.raises(StoreError) as gone:
        store.get("vendor_bank_account:VBA1")
    assert gone.value.code == "RB_NOT_FOUND"


def test_as_of_reads_serve_a_named_version_and_log_it() -> None:
    store, first, second = _store()
    got = store.get_many_as_of({"vendor_bank_account:VBA1": first})
    assert got["records"][0]["record"] == {"n": "1"} and got["records"][0]["version"] == first
    read = [e for e in store.ledger.events() if e["kind"] == "read"][-1]["payload"]
    assert read["versions"] == [first]  # type: ignore[index]
    query = store.query_as_of(
        "vendor_bank_account",
        {"op": "eq", "field": "n", "value": "1"},
        {"vendor_bank_account:VBA1": first},
    )
    assert [r["version"] for r in query["records"]] == [first]
    with pytest.raises(StoreError):
        store.get_many_as_of({"vendor_bank_account:OTHER": second})
