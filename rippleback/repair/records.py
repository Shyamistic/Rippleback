"""The record store as repair sees it: versions, their order and their values.

`RecordStore` is the port repair writes restores and tombstones through. `InMemoryRecords` is a
complete implementation for simulation mode and tests; the W02 store implements the same
operations once it runs behind the gateway (NOTES.md, W03 follow-up). A write needs the live
version as its base, and a delete is a tombstone version, never a row removal (tools.md section 4).
"""

from __future__ import annotations

import copy
import hashlib
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import rfc8785

Op = Literal["create", "update", "delete"]


class RecordConflict(Exception):
    """A write named a base version that is not the live one, or a record that does not exist."""


def value_hash(value: object) -> str:
    """SHA-256 of the RFC 8785 encoding of a record value (a tombstone's value is null)."""
    return hashlib.sha256(rfc8785.dumps(value)).hexdigest()  # type: ignore[arg-type]


@dataclass(frozen=True, slots=True)
class RecordVersion:
    """One version of one record. `value` is `None` for a tombstone."""

    version: str
    record_key: str
    table: str
    value: Mapping[str, Any] | None
    op: Op
    base: str | None
    seq_no: int
    epoch: int = 0
    restored_from: str | None = None
    seeded: bool = False

    @property
    def hash(self) -> str:
        return value_hash(self.value)


class RecordStore(Protocol):
    """What repair needs of the record store."""

    def live(self, record_key: str) -> RecordVersion | None: ...

    def version(self, ref: str) -> RecordVersion | None: ...

    def history(self, record_key: str) -> list[RecordVersion]: ...

    def keys(self) -> list[str]: ...

    def write(
        self,
        record_key: str,
        value: Mapping[str, Any] | None,
        *,
        base: str | None,
        epoch: int,
        restored_from: str | None = None,
    ) -> RecordVersion:
        """A new version of an existing record (`value` None writes a tombstone)."""
        ...

    def create(
        self, table: str, record_key: str, value: Mapping[str, Any], *, epoch: int
    ) -> RecordVersion: ...


class InMemoryRecords:
    """Versioned records in memory. Thread-safe: the gateway's tool server and repair share it."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._versions: dict[str, RecordVersion] = {}
        self._history: dict[str, list[str]] = {}
        self._n = 0

    def _mint(self) -> tuple[str, int]:
        self._n += 1
        return f"version:v{self._n:05d}", self._n

    def seed(self, table: str, record_key: str, value: Mapping[str, Any]) -> RecordVersion:
        """State that exists before the run: its writer is no event (`writer_event_seq` null)."""
        with self._lock:
            ref, n = self._mint()
            rec = RecordVersion(
                ref, record_key, table, copy.deepcopy(dict(value)), "create", None, n, seeded=True
            )
            self._put(rec)
            return rec

    def create(
        self, table: str, record_key: str, value: Mapping[str, Any], *, epoch: int = 0
    ) -> RecordVersion:
        with self._lock:
            live = self.live(record_key)
            if live is not None and live.value is not None:
                raise RecordConflict(f"record {record_key} already exists")
            ref, n = self._mint()
            rec = RecordVersion(
                ref, record_key, table, copy.deepcopy(dict(value)), "create", None, n, epoch
            )
            self._put(rec)
            return rec

    def write(
        self,
        record_key: str,
        value: Mapping[str, Any] | None,
        *,
        base: str | None,
        epoch: int = 0,
        restored_from: str | None = None,
    ) -> RecordVersion:
        with self._lock:
            live = self.live(record_key)
            if live is None:
                raise RecordConflict(f"no record {record_key}")
            if base is not None and base != live.version:
                raise RecordConflict(f"{base} is not the live version of {record_key}")
            ref, n = self._mint()
            op: Op = "delete" if value is None else ("create" if live.value is None else "update")
            rec = RecordVersion(
                ref,
                record_key,
                live.table,
                None if value is None else copy.deepcopy(dict(value)),
                op,
                live.version,
                n,
                epoch,
                restored_from,
            )
            self._put(rec)
            return rec

    def _put(self, rec: RecordVersion) -> None:
        self._versions[rec.version] = rec
        self._history.setdefault(rec.record_key, []).append(rec.version)

    def live(self, record_key: str) -> RecordVersion | None:
        with self._lock:
            history = self._history.get(record_key)
            return self._versions[history[-1]] if history else None

    def version(self, ref: str) -> RecordVersion | None:
        with self._lock:
            return self._versions.get(ref)

    def history(self, record_key: str) -> list[RecordVersion]:
        with self._lock:
            return [self._versions[ref] for ref in self._history.get(record_key, ())]

    def keys(self) -> list[str]:
        with self._lock:
            return sorted(self._history)

    def all_versions(self) -> list[RecordVersion]:
        with self._lock:
            return sorted(self._versions.values(), key=lambda v: v.seq_no)

    def live_state(self) -> dict[str, dict[str, Any]]:
        """Every live, non-deleted record: key to value (a copy)."""
        with self._lock:
            out: dict[str, dict[str, Any]] = {}
            for key in sorted(self._history):
                live = self._versions[self._history[key][-1]]
                if live.value is not None:
                    out[key] = copy.deepcopy(dict(live.value))
            return out

    def export_versions(
        self,
        writer_seq: Mapping[str, int],
        *,
        reverted: Iterable[str] = (),
        rederived: Iterable[str] = (),
    ) -> list[dict[str, Any]]:
        """The lines of `state/versions.jsonl` (bundle.md section 3), ascending by `seq_no`.

        `writer_seq` maps a version reference to the `seq` of the `write` event that produced it;
        a version absent from it was written before the run and gets null.
        """
        reverted_set, rederived_set = set(reverted), set(rederived)
        lines: list[dict[str, Any]] = []
        with self._lock:
            for rec in self.all_versions():
                live = self._history[rec.record_key][-1] == rec.version
                if not live:
                    status = "reverted" if rec.version in reverted_set else "superseded"
                elif rec.version in rederived_set:
                    status = "rederived"
                else:
                    status = "live"
                lines.append(
                    {
                        "version_id": rec.version,
                        "record_key": rec.record_key,
                        "table": rec.table,
                        "op": rec.op,
                        "seq_no": rec.seq_no,
                        "value_hash": rec.hash,
                        "value": copy.deepcopy(dict(rec.value)) if rec.value is not None else None,
                        "prev_version_id": rec.base,
                        "writer_event_seq": writer_seq.get(rec.version),
                        "status": status,
                        "rederived_from": None,
                        "epoch": rec.epoch,
                    }
                )
        return lines
