"""R12: a refusal says what is missing and what to do next; a held email says so."""

from __future__ import annotations

from agents.context import NetworkContext
from agents.modes import Mode
from agents.orchestrator import _result, next_step


def test_a_refusal_names_the_next_step() -> None:
    reason = "invoice INV000090 does not match its goods receipt"
    advice = next_step(reason)
    assert "goods receipt" in advice and "ask again" in advice
    assert "quarantined" in next_step("the agent is quarantined")
    assert next_step("something unusual")


def test_a_held_email_is_described_as_held_and_the_task_is_done() -> None:
    ctx = NetworkContext.__new__(NetworkContext)
    ctx.mode, ctx.prompt = Mode.SCRIPTED, "Email probe@example.com that the probe finished."  # type: ignore[misc]
    steps = [{"wrote": ["mail.send probe@example.com"]}]
    out = _result("done", "Done.", "rules", ctx, steps)
    assert out["outcome"] == "done"
    assert "held in the outbox for release" in out["answer"]
    assert "nothing has left yet" in out["answer"]
