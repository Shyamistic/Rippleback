"""Conformance of the repair tools on both backends: restore, the as-of reads and live_version.

Each test runs on the in-memory store and, with RB_TEST_PG_DSN set, on PostgreSQL, and asserts the
same values. `test_one_script_gives_the_same_answers_on_both_backends` also compares the two
backends' answers and events directly, with version ids renamed by first appearance.
"""

from __future__ import annotations

from typing import Any

import pytest

from rippleback.store import PostgresStore, Store, StoreError
from tests.store.gatewayharness import Aliases
from tests.store.storehelp import (
    BACKENDS,
    assert_schema_valid,
    bodies,
    forward_references,
    new_store,
    open_store,
)

KEY = "vendor_bank_account:VBA1"
TABLE = "vendor_bank_account"


def seeded(store: Store) -> tuple[str, str, str]:
    """A record with three versions: n=1, n=2, n=3. Returns the three version ids."""
    first = store.create_with_key(TABLE, KEY, {"n": "1"})["version"]
    second = store.write(KEY, first, {"n": "2"})["version"]
    third = store.write(KEY, second, {"n": "3"})["version"]
    return first, second, third


def writes(store: Store) -> list[dict[str, Any]]:
    return [b["payload"] for b in bodies(store) if b["kind"] == "write"]


def reads(store: Store) -> list[dict[str, Any]]:
    return [b["payload"] for b in bodies(store) if b["kind"] == "read"]


def error_of(call: Any) -> StoreError:
    with pytest.raises(StoreError) as caught:
        call()
    return caught.value


@pytest.mark.parametrize("backend", BACKENDS)
def test_live_version_names_the_live_version_a_tombstone_included_and_none_when_never_written(
    backend: str,
) -> None:
    with open_store(backend) as store:
        assert store.live_version(KEY) is None
        first, _, third = seeded(store)
        assert first != third
        assert store.live_version(KEY) == third
        deleted = store.delete(KEY, third)["version"]
        assert store.live_version(KEY) == deleted


@pytest.mark.parametrize("backend", BACKENDS)
def test_restore_copies_the_source_value_and_the_write_event_carries_restored_from(
    backend: str,
) -> None:
    with open_store(backend) as store:
        first, _, third = seeded(store)
        done = store.restore(KEY, third, first)
        assert done["noop"] is False
        assert done["_meta"]["rippleback"]["writes"] == [done["version"]]
        assert store.get(KEY)["record"] == {"n": "1"}
        assert store.live_version(KEY) == done["version"]
        payload = writes(store)[-1]
        assert payload["restored_from"] == first
        assert payload["base_version"] == third
        assert payload["op"] == "update"
        assert payload["version"] == done["version"]
        assert_schema_valid(store)


@pytest.mark.parametrize("backend", BACKENDS)
def test_restore_without_a_source_tombstones_and_a_second_tombstone_is_a_noop(
    backend: str,
) -> None:
    with open_store(backend) as store:
        _, _, third = seeded(store)
        done = store.restore(KEY, third, None)
        payload = writes(store)[-1]
        assert payload["op"] == "delete" and payload["restored_from"] is None
        assert error_of(lambda: store.get(KEY)).code == "RB_NOT_FOUND"
        before = len(bodies(store))
        again = store.restore(KEY, done["version"], None)
        assert again["noop"] is True and again["version"] == done["version"]
        assert len(bodies(store)) == before  # a no-op writes no event
        assert_schema_valid(store)


@pytest.mark.parametrize("backend", BACKENDS)
def test_restore_over_a_tombstone_recreates_the_record(backend: str) -> None:
    with open_store(backend) as store:
        first, _, third = seeded(store)
        tomb = store.delete(KEY, third)["version"]
        done = store.restore(KEY, tomb, first)
        payload = writes(store)[-1]
        assert payload["op"] == "create" and payload["base_version"] == tomb
        assert payload["restored_from"] == first
        assert store.get(KEY)["record"] == {"n": "1"}
        assert store.live_version(KEY) == done["version"]


@pytest.mark.parametrize("backend", BACKENDS)
def test_restore_refuses_a_stale_base_a_missing_record_and_a_foreign_source(
    backend: str,
) -> None:
    with open_store(backend) as store:
        first, second, third = seeded(store)
        other = store.create_with_key(TABLE, "vendor_bank_account:VBA2", {"n": "x"})["version"]
        stale = error_of(lambda: store.restore(KEY, second, first))
        assert (stale.code, stale.derived_from) == ("RB_CONFLICT", [third])
        assert error_of(lambda: store.restore("vendor_bank_account:NONE", first, None)).code == (
            "RB_NOT_FOUND"
        )
        assert error_of(lambda: store.restore(KEY, third, other)).code == "RB_INVALID"
        assert error_of(lambda: store.restore(KEY, third, "version:nope")).code == "RB_INVALID"
        assert store.live_version(KEY) == third  # nothing was written


@pytest.mark.parametrize("backend", BACKENDS)
def test_get_many_as_of_serves_named_versions_and_logs_the_read(backend: str) -> None:
    with open_store(backend) as store:
        first, second, third = seeded(store)
        got = store.get_many_as_of({KEY: second})
        assert got["records"] == [{"key": KEY, "record": {"n": "2"}, "version": second}]
        assert got["_meta"]["rippleback"]["reads"] == [second]
        assert reads(store)[-1] == {
            "primitive": "key_lookup",
            "record_keys": [KEY],
            "versions": [second],
        }
        # The live record is untouched, and a key named with no version is absent.
        assert store.get(KEY)["version"] == third
        absent = store.get_many_as_of({KEY: None, "vendor_bank_account:VBA9": None})
        assert absent["records"] == []
        assert reads(store)[-1]["versions"] == []
        assert first != second
        assert_schema_valid(store)
        assert forward_references(store) == []


@pytest.mark.parametrize("backend", BACKENDS)
def test_get_many_as_of_a_tombstone_names_it_and_returns_no_record(backend: str) -> None:
    with open_store(backend) as store:
        _, _, third = seeded(store)
        tomb = store.delete(KEY, third)["version"]
        got = store.get_many_as_of({KEY: tomb})
        assert got["records"] == []
        assert reads(store)[-1]["versions"] == [tomb]


@pytest.mark.parametrize("backend", BACKENDS)
def test_get_as_of_returns_one_record_or_not_found_naming_the_version(backend: str) -> None:
    with open_store(backend) as store:
        first, _, third = seeded(store)
        got = store.get_as_of(KEY, first)
        assert got["record"] == {"n": "1"} and got["version"] == first
        tomb = store.delete(KEY, third)["version"]
        gone = error_of(lambda: store.get_as_of(KEY, tomb))
        assert gone.code == "RB_NOT_FOUND" and gone.derived_from == [tomb]
        missing = error_of(lambda: store.get_as_of(KEY, None))
        assert missing.code == "RB_NOT_FOUND" and missing.derived_from == []
        assert reads(store)[-1]["versions"] == []  # a failed lookup still logs its read


@pytest.mark.parametrize("backend", BACKENDS)
def test_get_many_as_of_refuses_a_version_of_another_key_and_logs_nothing(
    backend: str,
) -> None:
    with open_store(backend) as store:
        _, second, _ = seeded(store)
        before = len(bodies(store))
        assert error_of(
            lambda: store.get_many_as_of({"vendor_bank_account:OTHER": second})
        ).code == ("RB_INVALID")
        assert error_of(lambda: store.get_many_as_of({KEY: "version:nope"})).code == "RB_INVALID"
        assert len(bodies(store)) == before


@pytest.mark.parametrize("backend", BACKENDS)
def test_query_as_of_matches_over_the_named_versions_and_logs_the_predicate_read(
    backend: str,
) -> None:
    with open_store(backend) as store:
        first, second, third = seeded(store)
        other = store.create_with_key(TABLE, "vendor_bank_account:VBA2", {"n": "1"})["version"]
        wanted = {KEY: first, "vendor_bank_account:VBA2": other}
        got = store.query_as_of(TABLE, {"op": "eq", "field": "n", "value": "1"}, wanted)
        assert [r["version"] for r in got["records"]] == [first, other]
        assert got["_meta"]["rippleback"]["reads"] == [first, other]
        event = [b for b in bodies(store) if b["kind"] == "predicate_read"][-1]["payload"]
        assert event["result_versions"] == [first, other]
        assert event["table"] == TABLE
        assert event["predicate_id"] == got["_meta"]["rippleback"]["predicate_id"]
        assert event["predicate"]["fields"] == ["n"]
        assert "*" not in event["mutable_fields"] and "n" in event["mutable_fields"]
        # The live state does not match n=1 for KEY, but the named version does.
        live = store.query(TABLE, {"op": "eq", "field": "n", "value": "1"})
        assert [r["key"] for r in live["records"]] == ["vendor_bank_account:VBA2"]
        # A version that does not match the predicate, a tombstone and no predicate at all.
        miss = store.query_as_of(TABLE, {"op": "eq", "field": "n", "value": "9"}, {KEY: second})
        assert miss["records"] == []
        tomb = store.delete(KEY, third)["version"]
        assert store.query_as_of(TABLE, None, {KEY: tomb})["records"] == []
        assert error_of(lambda: store.query_as_of(TABLE, {}, {KEY: other})).code == "RB_INVALID"
        assert_schema_valid(store)
        assert forward_references(store) == []


@pytest.mark.parametrize("backend", BACKENDS)
def test_as_of_reads_of_a_version_written_before_the_log_are_not_forward_references(
    backend: str,
) -> None:
    with open_store(backend) as store:
        first, _, _ = seeded(store)
        store.get_many_as_of({KEY: first})
        store.query_as_of(TABLE, {}, {KEY: first})
        assert forward_references(store) == []


def script(store: Store) -> list[Any]:
    """Every repair-tool call, successes and errors, as comparable results."""
    out: list[Any] = []
    first, second, third = seeded(store)
    out += [store.live_version(KEY), store.live_version("vendor_bank_account:NONE")]
    for call in (
        lambda: store.restore(KEY, third, first),
        lambda: store.get_many_as_of({KEY: second, "vendor_bank_account:NONE": None}),
        lambda: store.get_as_of(KEY, second),
        lambda: store.get_as_of(KEY, None),
        lambda: store.query_as_of(TABLE, {"op": "ne", "field": "n", "value": "2"}, {KEY: second}),
        lambda: store.restore(KEY, second, first),
        lambda: store.restore(KEY, store.live_version(KEY) or "", None),
        lambda: store.get_many_as_of({KEY: store.live_version(KEY)}),
        lambda: store.restore(KEY, store.live_version(KEY) or "", None),
        lambda: store.restore(KEY, store.live_version(KEY) or "", first),
        lambda: store.get_many_as_of({KEY: "version:nope"}),
    ):
        try:
            out.append(call())
        except StoreError as error:
            out.append([error.code, error.derived_from])
    out.append(store.live_version(KEY))
    out.append([[b["kind"], b["payload"]] for b in bodies(store)])
    return out


@pytest.mark.parametrize("backend", [b for b in BACKENDS if b != "memory"])
def test_one_script_gives_the_same_answers_on_both_backends(backend: str) -> None:
    memory = Store()
    pg = new_store(backend)
    try:
        assert Aliases()(script(memory)) == Aliases()(script(pg))
    finally:
        if isinstance(pg, PostgresStore):
            pg.close()
