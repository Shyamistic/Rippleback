"""Reading records and payloads out of the views the hook receives."""

from __future__ import annotations

from monitor_support import call_view, read_event, result_view

from rippleback.monitor.content import amount_minor, payload_of, records_in, strings, written_table
from rippleback.monitor.model import Alert, AlertAction, RootCandidate, hard, soft


def test_payload_prefers_structured_content_and_drops_meta() -> None:
    view = result_view("ignored")
    raw = {**view.result, "structuredContent": {"a": 1, "_meta": {"rippleback": {}}}}
    structured = type(view)(False, None, (), (), raw, "1" * 64)
    assert payload_of(structured) == {"a": 1}
    assert payload_of(result_view({"b": [1]})) == {"b": [1]}
    assert payload_of(result_view("plain text")) == "plain text"


def test_records_from_both_store_result_shapes() -> None:
    w05 = records_in(
        call_view("store.get", {"key": "invoice:INV1"}),
        result_view({"record": {"amount_minor": 5}, "version": "version:v1"}),
    )
    assert [(r.key, r.table, r.version, dict(r.value)) for r in w05] == [
        ("invoice:INV1", "invoice", "version:v1", {"amount_minor": 5})
    ]
    w03 = records_in(
        call_view("store.get", {"key": "invoice:INV1"}),
        result_view(
            {"record": {"key": "invoice:INV1", "value": {"x": 1}, "version": "version:v2"}}
        ),
    )
    assert w03[0].version == "version:v2" and dict(w03[0].value) == {"x": 1}
    many = records_in(
        call_view("store.query", {"table": "vendor", "predicate": {}}),
        result_view({"records": [{"key": "vendor:V1", "record": {"n": 1}, "version": "bad id"}]}),
    )
    assert many[0].key == "vendor:V1" and many[0].version is None


def test_version_falls_back_to_the_single_read_event() -> None:
    seen = records_in(
        call_view("store.get", {"key": "invoice:INV1"}),
        result_view({"record": {"a": 1}}, [read_event("version:v9")]),
    )
    assert seen[0].version == "version:v9"


def test_errors_carry_no_records() -> None:
    assert records_in(call_view("store.get", {"key": "k:1"}), result_view({}, error="E")) == []


def test_strings_amounts_and_tables() -> None:
    assert list(strings({"a": ["x", {"b": "y"}], "n": 1})) == [("a[0]", "x"), ("a[1].b", "y")]
    assert amount_minor({"amount": {"amount_minor": 12, "currency": "INR"}}) == 12
    assert amount_minor({"amount": True}) is None
    assert written_table(call_view("store.write", {"key": "vendor:V1"})) == "vendor"
    assert written_table(call_view("store.create", {"table": "payment"})) == "payment"
    assert written_table(call_view("store.get", {"key": "vendor:V1"})) is None


def test_alert_payload_matches_the_event_shape() -> None:
    signal = hard("monitor.canary", "read", "not a ref")
    assert signal.subject is None
    alert = Alert(
        "alert-1",
        "matcher-1",
        "t-1",
        "store.get",
        (signal, soft("monitor.scanner", "x", "document:" + "a" * 64)),
        AlertAction.HOLD,
        root_candidates=(RootCandidate("document:" + "a" * 64, 0.81234, "scanner"),),
    )
    payload = alert.to_payload()
    assert payload["action"] == "hold" and payload["incident_id"] is None
    assert payload["root_candidates"] == [
        {"ref": "document:" + "a" * 64, "score": 0.8123, "basis": "scanner"}
    ]
