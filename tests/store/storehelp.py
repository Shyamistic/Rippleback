"""Shared helpers for the store tests: both backends, event inspection and contract checks."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
import pytest

from rippleback.store import PostgresStore, Store
from tests.closure.schema import schema_errors

DSN = os.environ.get("RB_TEST_PG_DSN")

PG = pytest.param(
    "pg",
    marks=[pytest.mark.pg, pytest.mark.skipif(DSN is None, reason="RB_TEST_PG_DSN is not set")],
)
BACKENDS = ["memory", PG]
PG_ONLY = [
    pytest.mark.pg,
    pytest.mark.skipif(DSN is None, reason="RB_TEST_PG_DSN is not set"),
]

_BODY_KEYS = ("seq", "ts", "agent_id", "task_id", "kind", "epoch", "payload")


def reset_pg() -> None:
    """Empty every table the store writes, leaving the schema in place."""
    assert DSN is not None
    with psycopg.connect(DSN, autocommit=True) as connection:
        connection.execute(
            "TRUNCATE public.events, public.versions, public.reads, public.predicate_reads, "
            "public.documents, public.queue_items CASCADE"
        )
        connection.execute("ALTER SEQUENCE public.queue_enqueue_seq RESTART")


def new_store(backend: str) -> Store:
    """A store with no records, no queue items and an empty event log."""
    if backend == "memory":
        return Store()
    assert DSN is not None
    store = PostgresStore(DSN)
    reset_pg()
    return store


@contextmanager
def open_store(backend: str) -> Iterator[Store]:
    store = new_store(backend)
    try:
        yield store
    finally:
        if isinstance(store, PostgresStore):
            store.close()


def bodies(store: Store) -> list[dict[str, Any]]:
    """The store's events as schema `event_body` objects, in log order."""
    events = store.ledger.events()  # type: ignore[attr-defined]
    return [
        {key: event[key] for key in _BODY_KEYS if key in event and event[key] is not None}
        for event in events
    ]


def assert_schema_valid(store: Store) -> None:
    # The store does not know the calling task; the gateway stamps agent_id and task_id, which the
    # schema requires on every event.
    stamped = [{"agent_id": "agent_t", "task_id": "task_t", **body} for body in bodies(store)]
    errors = schema_errors(stamped)
    assert not errors, errors[:5]


def write_seq_of_versions(store: Store) -> dict[str, int]:
    """Version id -> seq of the `write` event that created it."""
    return {
        str(body["payload"]["version"]): int(body["seq"])
        for body in bodies(store)
        if body["kind"] == "write"
    }


def forward_references(store: Store) -> list[str]:
    """D00-56: every read or predicate result that names a version written later (or never)."""
    written = write_seq_of_versions(store)
    problems: list[str] = []
    for body in bodies(store):
        payload = body["payload"]
        if body["kind"] == "read":
            named = list(payload.get("versions", []))
        elif body["kind"] == "predicate_read":
            named = list(payload.get("result_versions", []))
        else:
            continue
        for version in named:
            if version not in written or written[version] >= body["seq"]:
                problems.append(
                    f"seq {body['seq']} names {version} written at {written.get(version)}"
                )
    return problems


def live_state(store: Store, keys: list[str]) -> dict[str, dict[str, Any]]:
    """The current records of `keys`, read through the public tools."""
    from rippleback.store import StoreError

    state: dict[str, dict[str, Any]] = {}
    for key in keys:
        try:
            state[key] = store.get(key)["record"]
        except StoreError as error:
            assert error.code == "RB_NOT_FOUND"
    return state
