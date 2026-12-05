"""Judge sessions: limits answer plain sentences, and one session's reset never wipes another's."""

from __future__ import annotations

from rippleback.llmproxy.config import NANO_PER_MINOR
from rippleback.sessions import Limits, SessionRegistry, session_key


def test_a_session_is_named_by_its_header_else_by_a_hash_of_the_caller() -> None:
    assert session_key({"Mcp-Session-Id": "abc"}) == "abc"
    assert session_key({"X-Rippleback-Session": "judge-7"}) == "judge-7"
    first = session_key({}, "10.0.0.1", "agent/1")
    assert first.startswith("anon-") and first == session_key({}, "10.0.0.1", "agent/1")
    assert first != session_key({}, "10.0.0.2", "agent/1")


def test_the_request_rate_is_per_session_and_recovers_after_a_minute() -> None:
    reg = SessionRegistry(Limits(requests_per_minute=3))
    for _ in range(3):
        assert reg.admit("a", 100.0) is None
    refused = reg.admit("a", 101.0)
    assert refused is not None and refused.reason == "rate_limit"
    assert "Wait a minute" in refused.message and "Traceback" not in refused.message
    assert reg.admit("b", 101.0) is None, "another session is not affected"
    assert reg.admit("a", 161.0) is None


def test_the_task_count_and_the_model_budget_are_per_session() -> None:
    reg = SessionRegistry(Limits(tasks=2, model_spend_minor=5))
    for n in range(2):
        assert reg.admit("a", 1.0, starts_task=True) is None
        reg.own_task("a", f"t{n}", 1.0)
    over = reg.admit("a", 2.0, starts_task=True)
    assert over is not None and over.reason == "task_limit"
    assert reg.admit("b", 2.0, starts_task=True) is None
    reg.add_spend("b", 5 * NANO_PER_MINOR, 3.0)
    spent = reg.admit("b", 4.0)
    assert spent is not None and spent.reason == "spend_limit" and "5 cents" in spent.message


def test_a_reset_is_refused_while_another_session_has_open_work_and_not_for_its_own() -> None:
    reg = SessionRegistry()
    reg.own_task("a", "task-1", 1.0)
    reg.own_incident("a", "inc-1", 1.0)
    refused = reg.guard_reset("b")
    assert refused is not None and refused.reason == "reset_refused"
    assert "inc-1" in refused.message and "Nothing was changed" in refused.message
    assert reg.guard_reset("a") is None, "a session may reset over its own open work"
    reg.close_incident("inc-1")
    assert reg.guard_reset("b") is not None, "the task is still in flight"
    reg.end_task("task-1")
    assert reg.guard_reset("b") is None


def test_ownership_scopes_reads_to_the_session_that_started_the_work() -> None:
    reg = SessionRegistry()
    reg.own_task("a", "task-1", 1.0)
    assert reg.owns("a", "task", "task-1") and not reg.owns("b", "task", "task-1")
