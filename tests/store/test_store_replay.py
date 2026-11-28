"""Property: replaying the version history reproduces the live state, on both backends."""

from __future__ import annotations

import itertools
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from rippleback.store import PostgresStore, Store, StoreError, replay_versions
from tests.store.storehelp import (
    DSN,
    assert_schema_valid,
    forward_references,
    live_state,
    new_store,
)

KEYS = ["invoice:A", "invoice:B", "vendor:V1"]
STATUS = st.sampled_from(["new", "approved", "paid", "held"])

operation = st.one_of(
    st.tuples(st.just("create"), st.integers(0, 2), STATUS),
    st.tuples(st.just("write"), st.integers(0, 2), STATUS),
    st.tuples(st.just("delete"), st.integers(0, 2), st.none()),
    st.tuples(st.just("stale_write"), st.integers(0, 2), STATUS),
    st.tuples(st.just("read"), st.integers(0, 2), st.none()),
    st.tuples(st.just("query"), st.integers(0, 1), STATUS),
)


def value_for(key: str, status: str, counter: int) -> dict[str, Any]:
    table, name = key.split(":")
    identifier = {"invoice": "invoice_number", "vendor": "vendor_id"}[table]
    return {identifier: name, "vendor_id": "V1", "status": status, "n": counter}


def run_script(store: Store, operations: list[tuple[str, int, Any]]) -> None:
    """Apply the operations to `store` and to a plain-dict model, then compare three views."""
    model: dict[str, dict[str, Any]] = {}
    current: dict[str, str] = {}  # key -> live version id, tombstones included
    old: dict[str, list[str]] = {}  # key -> superseded version ids
    for counter, (kind, index, status) in enumerate(operations):
        key = KEYS[index % len(KEYS)]
        table = key.split(":")[0]
        value = value_for(key, status or "new", counter)
        if kind == "create":
            try:
                result = store.create(table, value)
            except StoreError as error:
                assert error.code == "RB_CONFLICT" and key in model
                continue
            assert key not in model
            if key in current:
                old.setdefault(key, []).append(current[key])
            model[key], current[key] = value, result["version"]
        elif kind == "write" and key in model:
            result = store.write(key, current[key], value)
            old.setdefault(key, []).append(current[key])
            model[key], current[key] = value, result["version"]
        elif kind == "delete" and key in model:
            result = store.delete(key, current[key])
            old.setdefault(key, []).append(current[key])
            del model[key]
            current[key] = result["version"]
        elif kind == "stale_write" and old.get(key):
            with pytest.raises(StoreError) as caught:
                store.write(key, old[key][0], value)
            assert caught.value.code in {"RB_CONFLICT", "RB_NOT_FOUND"}
        elif kind == "read":
            try:
                got = store.get(key)
            except StoreError as error:
                assert error.code == "RB_NOT_FOUND" and key not in model
            else:
                assert got["record"] == model[key] and got["version"] == current[key]
        elif kind == "query":
            wanted = {"op": "eq", "field": "status", "value": status}
            found = store.query(table, wanted)["records"]
            expected = {
                k for k, v in model.items() if k.startswith(table + ":") and v["status"] == status
            }
            assert {r["key"] for r in found} == expected

    history = store.versions()
    replayed = replay_versions(history)
    assert replayed == model, "replaying the version history differs from the model"
    assert replayed == live_state(store, KEYS), "replay differs from what the tools return"
    for key in KEYS:
        chain = [v for v in history if v.key == key]
        for before, after in itertools.pairwise(chain):
            assert after.previous in (before.version_id, None)
            if after.previous is None:
                assert before.value is None, "a version without a base must follow a tombstone"
    assert [v.seq for v in history] == sorted(v.seq for v in history)
    assert forward_references(store) == []
    assert_schema_valid(store)
    assert store.ledger.verify_chain().valid  # type: ignore[attr-defined]


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(operation, max_size=25))
def test_replay_reproduces_live_state_in_memory(operations: list[tuple[str, int, Any]]) -> None:
    run_script(new_store("memory"), operations)


_pg_store: PostgresStore | None = None


@pytest.mark.pg
@pytest.mark.skipif(DSN is None, reason="RB_TEST_PG_DSN is not set")
@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(operation, max_size=25))
def test_replay_reproduces_live_state_on_postgres(operations: list[tuple[str, int, Any]]) -> None:
    global _pg_store
    if _pg_store is None:
        _pg_store = new_store("pg")  # type: ignore[assignment]
    else:
        from tests.store.storehelp import reset_pg

        reset_pg()
    assert _pg_store is not None
    run_script(_pg_store, operations)


@pytest.fixture(scope="module", autouse=True)
def _close_pg_store() -> Any:
    yield
    if _pg_store is not None:
        _pg_store.close()
