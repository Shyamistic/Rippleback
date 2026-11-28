"""The in-memory LedgerView: the indexes closure() relies on, and loading an exported bundle."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from rippleback.closure.memview import BundleError, InMemoryLedgerView, ViewError
from rippleback.closure.view import Footprint, LedgerView, VersionMeta, VersionSite

from .logbuilder import LogBuilder
from .schema import FIXTURES, load_json


def phantom_log() -> LogBuilder:
    b = LogBuilder()
    b.query("t_early", "invoice", ["status"], [])  # 1: before the write, not reached
    b.write("t_w", "version:v_inv1", "invoice:INV1", base="version:v_inv0")  # 2
    b.query("t_r", "invoice", ["status"], ["version:v_other"])  # 3: R4(b) reader
    b.query("t_i", "invoice", ["invoice_number"], [])  # 4: immutable fields only
    b.query("t_p", "payment", ["status"], [])  # 5: other table
    b.read("t_k", ["version:v_inv1"])  # 6: direct read
    b.query("t_a", "invoice", ["invoice_number"], ["version:v_inv1"])  # 7: R4(a) only
    return b


def test_inputs_touching_direct_and_phantom() -> None:
    view = InMemoryLedgerView.from_bodies(phantom_log().events)
    touching = view.inputs_touching("version:v_inv1")
    assert [inp.seq for inp in touching] == [3, 6, 7]
    assert [inp.task_id for inp in touching] == ["t_r", "t_k", "t_a"]
    assert [inp.seq for inp in view.inputs_touching("version:v_other")] == [3]
    assert view.inputs_touching("version:v_unknown") == ()


def test_outputs_after_is_strict_and_ordered() -> None:
    b = LogBuilder()
    b.write("t", "version:a", "invoice:I1", op="create")  # 1
    b.read("t", ["version:x"])  # 2
    b.send("t", "message:m")  # 3
    b.effect("t", "effect:e")  # 4
    b.spawn("t", "u")  # 5
    view = InMemoryLedgerView.from_bodies(b.events)
    assert [o.seq for o in view.outputs_after("t", 0)] == [1, 3, 4, 5]
    assert [o.seq for o in view.outputs_after("t", 3)] == [4, 5]
    assert [o.product for o in view.outputs_after("t", 2)] == [
        "message:m",
        "effect:e",
        "task:u",
    ]
    assert view.outputs_after("t", 5) == ()
    assert view.outputs_after("nobody", 0) == ()


def test_versions_effects_and_tasks() -> None:
    b = LogBuilder()
    b.task_start("t1", "cfg1", parent_message="message:m0")  # 1
    b.write("t1", "version:v1", "vendor:V1", op="create")  # 2
    b.write("t1", "version:v2", "vendor:V1", base="version:v1")  # 3
    b.effect("t1", "effect:e1")  # 4
    b.effect("t1", "effect:e2")  # 5
    b.release("effect:e1")  # 6
    b.spawn("t1", "t2")  # 7
    b.task_end("t1")  # 8
    view = InMemoryLedgerView.from_bodies(b.events)
    assert [v.ref for v in view.versions_of("vendor:V1")] == ["version:v1", "version:v2"]
    live = view.live_version("vendor:V1")
    assert live is not None and (live.ref, live.op, live.base_version) == (
        "version:v2",
        "update",
        "version:v1",
    )
    assert view.live_version("vendor:V9") is None
    effects = view.effects_of("t1")
    assert [(e.ref, e.release_seq, e.release_outcome) for e in effects] == [
        ("effect:e1", 6, "executed"),
        ("effect:e2", None, None),
    ]
    task = view.task("t1")
    assert task is not None
    assert (task.config_version, task.parent_message, task.started_seq, task.ended_seq) == (
        "cfg1",
        "message:m0",
        1,
        8,
    )
    assert (task.first_seq, task.last_seq, task.end_status) == (1, 8, "ok")
    child = view.task("t2")
    assert child is not None and child.spawned_at == (7,) and child.first_seq is None
    assert view.task("t9") is None


def test_events_are_presented_in_seq_order_and_seq_is_unique() -> None:
    events = phantom_log().events
    view = InMemoryLedgerView.from_bodies(reversed(events))
    assert [e.seq for e in view.events_in_seq_order()] == list(range(1, len(events) + 1))
    with pytest.raises(ViewError):
        InMemoryLedgerView.from_bodies([events[0], events[0]])


def test_view_satisfies_the_protocol() -> None:
    view: LedgerView = InMemoryLedgerView.from_bodies(phantom_log().events)
    assert len(view.events_in_seq_order()) == 7


def write_bundle(path: Path, lines: list[dict[str, object]], extra: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w") as bundle:
        text = "".join(json.dumps(line) + "\n" for line in lines)
        bundle.writestr("events.jsonl", text)
        for name, data in extra.items():
            bundle.writestr(name, data)


def test_from_bundle_matches_from_bodies(tmp_path: Path) -> None:
    events = load_json(FIXTURES / "events" / "incident_inc_0007.json")
    payload = events[2]["payload"]
    digest = events[2]["payload_hash"]
    out_of_line = [dict(e) for e in events]
    out_of_line[2] = {**events[2], "payload": {}, "payload_ref": digest}
    path = tmp_path / "bundle.zip"
    write_bundle(path, out_of_line, {f"payloads/{digest}.json": json.dumps(payload).encode()})
    from_bundle = InMemoryLedgerView.from_bundle(path)
    from_bodies = InMemoryLedgerView.from_bodies(events)
    assert from_bundle.events_in_seq_order() == from_bodies.events_in_seq_order()
    for ref in ("version:v_bank1", "version:v_pmt1"):
        assert from_bundle.inputs_touching(ref) == from_bodies.inputs_touching(ref)
    assert from_bundle.outputs_after("t_pay1", 0) == from_bodies.outputs_after("t_pay1", 0)


def test_from_bundle_reads_the_version_table_and_filters_epochs(tmp_path: Path) -> None:
    """state/versions.jsonl is the version table (closure_spec.md section 2). Its lines carry no
    `op`, so it is inferred from bundle.md section 3; a version the events write keeps the site
    its writing event gives it. `below_epoch` keeps only the events of earlier epochs."""
    events = load_json(FIXTURES / "events" / "incident_inc_0007.json")
    seeded = {
        "version_id": "version:v_seed",
        "record_key": "vendor:VS",
        "table": "vendor",
        "seq_no": 1,
        "value": {"name": "seed"},
        "prev_version_id": None,
        "writer_event_seq": None,
    }
    tomb = {**seeded, "version_id": "version:v_tomb", "value": None, "prev_version_id": "x"}
    upd = {**seeded, "version_id": "version:v_upd", "prev_version_id": "version:v_seed"}
    written = {**seeded, "version_id": "version:v_bank1", "table": "elsewhere"}
    lines = "".join(json.dumps(row) + "\n" for row in (seeded, tomb, upd, written))
    path = tmp_path / "bundle.zip"
    write_bundle(path, events, {"state/versions.jsonl": lines.encode()})
    view = InMemoryLedgerView.from_bundle(path)
    ops = {
        ref: view.version_site(ref) for ref in ("version:v_seed", "version:v_tomb", "version:v_upd")
    }
    assert ops == {
        "version:v_seed": VersionSite("vendor", 0, "create"),
        "version:v_tomb": VersionSite("vendor", 0, "delete"),
        "version:v_upd": VersionSite("vendor", 0, "update"),
    }
    assert view.version_site("version:v_bank1") == VersionSite("vendor_bank_account", 1, "update")
    original = InMemoryLedgerView.from_bundle(path, below_epoch=1)
    assert {e.epoch for e in original.events_in_seq_order()} == {0}
    assert len(original.events_in_seq_order()) < len(view.events_in_seq_order())


def test_epoch_and_version_metadata() -> None:
    """`view.epoch` is the repair epoch the view is for; `version()` places a version from its
    writing event, or from the version table when it was written before the view, and never a
    table row the view's own range should have written (a later epoch's restore)."""
    events = load_json(FIXTURES / "events" / "incident_inc_0007.json")
    rows = [
        {
            "version_id": "version:v_bank0",
            "record_key": "vendor_bank_account:VBA1",
            "table": "vendor_bank_account",
            "op": "create",
            "writer_event_seq": None,
        },
        {
            "version_id": "version:v_bank2",
            "record_key": "vendor_bank_account:VBA1",
            "table": "vendor_bank_account",
            "op": "update",
            "writer_event_seq": 11,
            "epoch": 1,
        },
    ]
    full = InMemoryLedgerView.from_bodies(events, versions=rows)
    earlier = InMemoryLedgerView.from_bodies(events, versions=rows, below_epoch=1)
    assert (full.epoch, earlier.epoch) == (2, 1)
    assert earlier.version("version:v_bank1") == VersionMeta(
        "version:v_bank1", "vendor_bank_account:VBA1", "vendor_bank_account", "update", 1, 0
    )
    assert earlier.version("version:v_bank0") == VersionMeta(
        "version:v_bank0", "vendor_bank_account:VBA1", "vendor_bank_account", "create", None, 0
    )
    assert earlier.version("version:v_bank2") is None  # written in epoch 1, outside this view
    assert full.version("version:v_bank2") is not None
    assert earlier.version_site("version:v_bank2") is None
    assert earlier.version("version:v_nowhere") is None


def test_footprint_of_a_suffix() -> None:
    b = LogBuilder()
    b.read("t", ["version:v_a0"], ["invoice:A"])  # 1: before from_seq, ignored
    b.write("t", "version:v_a1", "invoice:A", base="version:v_a0")  # 2
    b.read("t", ["version:v_a1"], ["invoice:A", "invoice:MISSING"])  # 3: one found, one absent
    b.read("t", ["version:v_tomb"], ["vendor:GONE"])  # 4: unplaced tombstone, paired by order
    b.write("t", "version:v_p", "payment:P", op="create")  # 5
    b.write("t", "version:v_d", "vendor:V", op="delete", base="version:v_v0")  # 6
    b.send("t", "message:m1", to_agent="approver")  # 7
    b.send("t", "message:m2", to_agent="approver")  # 8
    b.effect("t", "effect:e1", kind="bank.payout")  # 9
    b.spawn("t", "child")  # 10
    b.claim("t", "queue_item:q1")  # 11: a claim is not a key read
    b.write("u", "version:v_u", "invoice:U", op="create")  # 12: another task
    view = InMemoryLedgerView.from_bodies(b.events)
    assert view.footprint("t", 2) == Footprint(
        writes=frozenset(
            {("invoice:A", "update"), ("payment:P", "create"), ("vendor:V", "delete")}
        ),
        found_present=frozenset({"invoice:A", "vendor:GONE"}),
        found_absent=frozenset({"invoice:MISSING"}),
        messages=frozenset({("approver", 2)}),
        effects=frozenset({("bank.payout", 1)}),
        spawns=frozenset({("worker", 1)}),
    )
    assert view.footprint("t", 11).writes == frozenset()
    assert view.footprint("nobody", 1) == Footprint(*(frozenset(),) * 6)


def test_from_bundle_errors(tmp_path: Path) -> None:
    empty = tmp_path / "empty.zip"
    write_bundle(empty, [], {})
    assert InMemoryLedgerView.from_bundle(empty).events_in_seq_order() == ()
    no_events = tmp_path / "no_events.zip"
    with zipfile.ZipFile(no_events, "w") as bundle:
        bundle.writestr("bundle.json", "{}")
    with pytest.raises(BundleError):
        InMemoryLedgerView.from_bundle(no_events)
    missing_payload = tmp_path / "missing_payload.zip"
    line = {**load_json(FIXTURES / "events" / "incident_inc_0007.json")[0], "payload_ref": "ab"}
    write_bundle(missing_payload, [line], {})
    with pytest.raises(BundleError):
        InMemoryLedgerView.from_bundle(missing_payload)
    not_a_zip = tmp_path / "not_a_zip.zip"
    not_a_zip.write_bytes(b"not a zip")
    with pytest.raises(BundleError):
        InMemoryLedgerView.from_bundle(not_a_zip)
