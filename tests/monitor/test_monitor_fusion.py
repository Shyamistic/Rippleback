"""The two-signal fusion policy and root ranking."""

from __future__ import annotations

from monitor_support import Clock, call_view, read_event, result_view, write_event

from rippleback.monitor.config import MonitorConfig
from rippleback.monitor.fusion import Fusion
from rippleback.monitor.model import Alert, AlertAction, hard, soft
from rippleback.monitor.ranking import RootRanker
from rippleback.monitor.state import MonitorState, TaskState

DOC = "document:" + "a" * 64
SCAN = soft("monitor.scanner", "hidden_element", DOC)
SCAN_2 = soft("monitor.scanner", "html_comment", DOC)
RTD = soft("monitor.read_then_deviate", "new payee", DOC)
CANARY = hard("monitor.canary", "canary read")


def test_no_signal_is_no_action() -> None:
    assert Fusion().decide([]) is AlertAction.NONE


def test_one_soft_signal_holds_the_action() -> None:
    assert Fusion().decide([SCAN]) is AlertAction.HOLD


def test_several_signals_from_one_detector_still_only_hold() -> None:
    assert Fusion().decide([SCAN, SCAN_2]) is AlertAction.HOLD


def test_two_independent_soft_signals_quarantine() -> None:
    assert Fusion().decide([SCAN, RTD]) is AlertAction.QUARANTINE


def test_any_hard_signal_quarantines() -> None:
    assert Fusion().decide([CANARY]) is AlertAction.QUARANTINE
    assert Fusion().decide([CANARY], output=False) is AlertAction.QUARANTINE


def test_on_a_read_soft_signals_only_flag() -> None:
    assert Fusion().decide([SCAN], output=False) is AlertAction.NONE
    assert Fusion().decide([SCAN, RTD], output=False) is AlertAction.QUARANTINE


def alert(task: str, *signals: object) -> Alert:
    return Alert("alert-1", "a-1", task, "bank.payout", tuple(signals), AlertAction.HOLD)  # type: ignore[arg-type]


def world() -> MonitorState:
    """matcher t-1 reads a document and invoice v1 and writes v2; payments t-2 reads v2."""
    clock, state = Clock(), MonitorState(MonitorConfig())
    matcher = call_view("doc.get", {"doc_id": DOC}, task="t-1")
    state.after_call(
        matcher, result_view({"document": {}}, [read_event(documents=[DOC])]), clock.now()
    )
    get = call_view("store.get", {"key": "invoice:INV1"}, task="t-1")
    state.after_call(get, result_view({"record": {"a": 1}, "version": "version:v1"}), clock.now())
    write = call_view("store.write", {"key": "invoice:INV1", "value": {}}, task="t-1")
    state.after_call(
        write,
        result_view(
            {"key": "invoice:INV1", "record": {"a": 2}, "version": "version:v2"},
            [write_event("version:v2", "invoice:INV1")],
        ),
        clock.now(),
    )
    pay = call_view("store.get", {"key": "invoice:INV1"}, role="payments", task="t-2")
    state.after_call(pay, result_view({"record": {"a": 2}, "version": "version:v2"}), clock.now())
    return state


def test_signal_subjects_rank_first_and_are_selected_when_hard_or_scanner() -> None:
    state = world()
    ranked = RootRanker(state).rank(alert("t-2", RTD))
    assert ranked[0].ref == DOC and ranked[0].score == 0.8 and not ranked[0].auto
    ranked = RootRanker(state).rank(alert("t-2", SCAN))
    assert RootRanker.select(ranked) == ranked[0] and ranked[0].ref == DOC


def test_flagged_ancestors_are_found_through_the_writer() -> None:
    state = world()
    state.tasks["t-1"].flags[DOC] = [SCAN]
    ranked = RootRanker(state).rank(alert("t-2", soft("monitor.invariant", "amount")))
    refs = [c.ref for c in ranked]
    assert refs[0] == DOC and ranked[0].auto
    assert "version:v1" in refs and "task:t-2" in refs
    assert "version:v2" not in refs  # written by an observed task: traced through, not a root


def test_a_changed_configuration_is_an_automatic_candidate() -> None:
    state = world()
    clock = Clock()
    later = call_view("store.get", {"key": "invoice:INV2"}, task="t-3", config="cfg-2")
    state.after_call(later, result_view({"record": {"b": 1}}), clock.now())
    ranked = RootRanker(state).rank(alert("t-3", soft("monitor.invariant", "x")))
    assert ranked[0].ref == "config:cfg-2" and ranked[0].auto


def test_ranking_is_bounded_and_ignores_malformed_refs() -> None:
    state = MonitorState(MonitorConfig(max_root_candidates=2))
    state.tasks["t-9"] = TaskState("t-9", "a", "r", "")
    state.tasks["t-9"].inputs = ["version:x1", "version:x2", "version:x3", "not a ref"]
    ranked = RootRanker(state).rank(alert("t-9"))
    assert [c.ref for c in ranked] == ["version:x3", "version:x2"]
