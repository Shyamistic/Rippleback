"""Judge sessions: limits answer plain sentences, and one session's reset never wipes another's."""

from __future__ import annotations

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
    reg = SessionRegistry(Limits(tasks=2, model_actions=2))
    for n in range(2):
        assert reg.admit("a", 1.0, starts_task=True) is None
        reg.own_task("a", f"t{n}", 1.0)
    over = reg.admit("a", 2.0, starts_task=True)
    assert over is not None and over.reason == "task_limit"
    assert reg.admit("b", 2.0, starts_task=True) is None
    assert reg.admit("b", 3.0, model_action=True) is None
    assert reg.admit("b", 3.0, model_action=True) is None
    spent = reg.admit("b", 4.0, model_action=True)
    assert spent is not None and spent.reason == "spend_limit" and "2 AI-driven" in spent.message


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


def test_ids_belong_to_the_first_session_that_works_on_them() -> None:
    reg = SessionRegistry()
    assert reg.visible("b", "task", "task:seeded"), "an unowned id is visible to all"
    assert reg.claim("a", "task", "task:task-1", 1.0)
    assert reg.owns("a", "task", "task-1") and not reg.owns("b", "task", "task-1")
    assert not reg.visible("b", "task", "task:task-1") and reg.visible("a", "task", "task-1")
    assert not reg.claim("b", "task", "task-1", 2.0), "a second session cannot take it"


def test_an_idle_session_expires_and_its_open_incident_stops_blocking_a_reset() -> None:
    reg = SessionRegistry()
    reg.admit("a", 0.0)
    reg.own_incident("a", "inc-1", 0.0)
    reg.admit("b", 100.0)
    refused = reg.guard_reset("b", 100.0)
    assert refused is not None and refused.reason == "reset_refused"
    assert "inc-1" in refused.message
    assert "expires in about 9 minutes" in refused.message, refused.message
    assert "Nothing was changed" in refused.message
    reg.admit("b", 590.0)
    assert reg.guard_reset("b", 590.0) is not None, "still live at 590 s"
    again = reg.guard_reset("b", 599.0)
    assert again is not None and "less than a minute" in again.message
    reg.admit("b", 601.0)
    assert reg.guard_reset("b", 601.0) is None, "a's ownership expired at 600 s"
    assert reg.foreign_work("b", 601.0, expired=True) == [("incident", "inc-1", "a")]


def test_a_call_keeps_a_session_live_and_an_unowned_incident_never_blocks() -> None:
    reg = SessionRegistry()
    reg.admit("a", 0.0)
    reg.own_incident("a", "inc-1", 0.0)
    reg.admit("a", 500.0)
    reg.admit("b", 700.0)
    assert reg.guard_reset("b", 700.0) is not None, "a called at 500 s, so it lives to 1100 s"
    reg.release("incident", "inc-1")
    assert reg.guard_reset("b", 700.0) is None, "an incident nobody owns blocks nothing"


def test_a_session_can_always_reset_its_own_world() -> None:
    reg = SessionRegistry()
    reg.admit("a", 0.0)
    reg.own_incident("a", "inc-1", 0.0)
    reg.own_task("a", "task-1", 0.0)
    assert reg.guard_reset("a", 1.0) is None


def test_every_session_reads_every_incident_but_changes_only_its_own_or_an_expired_one() -> None:
    reg = SessionRegistry()
    reg.admit("a", 0.0)
    reg.admit("b", 0.0)
    assert reg.claim("a", "incident", "inc-1", 0.0)
    assert reg.visible("b", "incident", "inc-1"), "an incident is never hidden"
    assert not reg.may_change("b", "incident", "inc-1", 10.0)
    assert reg.may_change("a", "incident", "inc-1", 10.0)
    assert reg.may_change("b", "incident", "inc-nobody", 10.0), "no owner: any session"
    reg.share("b", "incident", "inc-1")
    assert reg.may_change("b", "incident", "inc-1", 10.0), "b injected a fault that produced it"
    reg2 = SessionRegistry()
    reg2.admit("a", 0.0)
    reg2.claim("a", "incident", "inc-2", 0.0)
    reg2.admit("c", 650.0)
    assert reg2.may_change("c", "incident", "inc-2", 650.0), "a expired at 600 s"
    assert reg2.claim("c", "task", "task-9", 650.0)
    reg2.claim("a", "task", "task-8", 0.0)
    assert reg2.claim("c", "task", "task-8", 650.0), "a task of an expired session passes on"


def test_idle_sessions_with_no_open_work_are_forgotten_so_the_registry_stays_small() -> None:
    reg = SessionRegistry()
    for n in range(3000):
        reg.admit(f"visitor-{n}", float(n))
    reg.admit("late", 3000.0 + 3700.0)
    reg.prune(3000.0 + 3700.0)
    assert len(reg._sessions) < 20, len(reg._sessions)
    holder = SessionRegistry()
    holder.admit("h", 0.0)
    holder.own_incident("h", "inc-1", 0.0)
    holder.prune(10_000.0)
    assert holder.owner("incident", "inc-1") == "h", "open work is kept until a reset"
