"""The any-prompt path: workspace tools, the general assistant and what the orchestrator answers.
The gateway, store, effect server and proxy are real and in one process (`netrig`); the model is a
scripted provider (`AssistantModel`), so these tests show the plumbing, not Nova's judgement.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from fakemodel import FakeModel, _call
from general_prompts import effects_of
from netrig import network_rig

from agents.modes import Mode
from rippleback.llmproxy.providers import completion
from rippleback.llmproxy.types import ProviderReply, estimate_tokens
from rippleback.store import Store, StoreServer
from rippleback.store.server import StoreError
from rippleback.store.workspace import Workspace, calc_eval, calc_stats


class AssistantModel(FakeModel):
    """Plans every prompt as a general task, and drives the assistant with a fixed script."""

    async def complete(self, body: dict[str, Any]) -> ProviderReply:
        names = {t["function"]["name"] for t in body.get("tools") or []}
        if "general_task" not in names and "ws_create" not in names:
            return await super().complete(body)
        self.calls.append(body)
        messages = body["messages"]
        if "general_task" in names:
            self.requests.append("planning")
            calls = [_call("general_task", {})]
        else:
            self.requests.append("loop")
            calls = [self._assist(messages)]
        text = json.dumps(messages)
        return ProviderReply(
            completion(
                ident=f"chatcmpl-assist-{len(self.calls)}",
                model=str(body.get("model")),
                content=None,
                tool_calls=calls,
                finish_reason="tool_calls",
                input_tokens=estimate_tokens(text),
                output_tokens=estimate_tokens(json.dumps(calls)),
            ),
            estimate_tokens(text),
            estimate_tokens(json.dumps(calls)),
        )

    @staticmethod
    def _assist(messages: list[dict[str, Any]]) -> dict[str, Any]:
        request = str(messages[1]["content"])
        step = sum(1 for m in messages if m["role"] == "tool")
        if "delete all" in request.lower():
            return _call(
                "finish",
                {"status": "refused", "summary": "I changed nothing: bulk deletion is refused."},
            )
        if step == 0:
            return _call(
                "ws_create",
                {"title": "Welcome", "body": "Hello and welcome.", "kind": "document"},
            )
        if step == 1:
            return _call("calc_eval", {"expression": "2450 * 0.18"})
        if step == 2:
            return _call("rec_put", {"collection": "tax", "id": "vat", "fields": {"vat": 441}})
        if step == 3:
            return _call("mail_send", {"to": "ops@example.com", "subject": "Hi", "body": "Hello"})
        return _call(
            "finish",
            {"status": "done", "summary": "Saved workspace_doc:Welcome. 18% of 2450 is 441."},
        )


def test_a_general_request_is_completed_through_the_gateway_and_leaves_versioned_records() -> None:
    async def run() -> None:
        async with network_rig(mode=Mode.L1, provider=AssistantModel()) as rig:
            task_id = rig.submit("Write a welcome note and save it as Welcome.")
            taken = await rig.consumer.run_once()
            assert taken is not None and taken.error is None, taken
            result = taken.result or {}
            assert result["outcome"] == "done" and "441" in result["answer"]
            written = result["records_written"]
            assert "ws.create workspace_doc:Welcome" in written
            assert "rec.put workspace_record:tax.vat" in written
            assert any(w.startswith("mail.send ops@example.com") for w in written)
            doc = rig.store.get("workspace_doc:Welcome")["record"]
            assert doc["kind"] == "document" and doc["revision"] == 1
            assert rig.store.get("workspace_record:tax.vat")["record"]["fields"] == {"vat": 441}
            kinds = [e["kind"] for e in rig.events()]
            assert kinds.count("write") >= 2 and "task_end" in kinds
            starts = [e for e in rig.events() if e["kind"] == "task_start"]
            assert {e["agent_id"] for e in starts} == {"orchestrator", "assistant"}
            sent = [e for e in effects_of(rig.outbox) if e["kind"] == "mail.send"]
            assert len(sent) == 1 and sent[0]["payload"]["to"] == "ops@example.com"
            assert rig.end_detail(task_id)["outcome"] == "done"

    asyncio.run(run())


def test_a_refusal_explains_what_was_done_instead_and_changes_nothing() -> None:
    async def run() -> None:
        async with network_rig(mode=Mode.L1, provider=AssistantModel()) as rig:
            rig.submit("Delete all invoices.")
            taken = await rig.consumer.run_once()
            assert taken is not None and taken.result is not None
            assert taken.outcome == "cannot_do"
            assert taken.result["answer"] == "I changed nothing: bulk deletion is refused."
            assert rig.store.query("workspace_doc")["records"] == []

    asyncio.run(run())


def _store() -> tuple[Store, Workspace]:
    store = Store()
    return store, Workspace(store)


def test_documents_are_versioned_and_deleted_documents_stay_in_history() -> None:
    _, ws = _store()
    made = ws.create("Q4 goals", "one", doc_id="Q4-goals")
    assert made["key"] == "workspace_doc:Q4-goals"
    ws.update("Q4-goals", append="two")
    assert ws.read("Q4-goals")["record"]["body"] == "one\ntwo"
    assert ws.read("Q4-goals")["record"]["revision"] == 2
    gone = ws.delete("Q4-goals")
    assert gone["_meta"]["rippleback"]["writes"] and gone["_meta"]["rippleback"]["reads"]
    with pytest.raises(StoreError, match="no record"):
        ws.read("Q4-goals")
    assert ws.list()["documents"] == []
    ws.create("a", "b", doc_id="x")
    with pytest.raises(StoreError, match="exists"):
        ws.create("a", "b", doc_id="x")


def test_records_are_created_then_merged_and_filtered() -> None:
    _, ws = _store()
    assert ws.rec_put("contacts", "asha", {"city": "Pune"})["created"] is True
    again = ws.rec_put("contacts", "asha", {"email": "a@example.com"})
    assert again["created"] is False
    assert ws.rec_get("contacts", "asha")["record"]["fields"] == {
        "city": "Pune",
        "email": "a@example.com",
    }
    ws.rec_put("contacts", "tom", {"city": "Oslo"})
    assert ws.rec_list("contacts", {"city": "Oslo"})["count"] == 1
    ws.rec_delete("contacts", "tom")
    assert ws.rec_list("contacts")["count"] == 1


def test_the_workspace_tools_are_served_by_the_store_mcp_server() -> None:
    server = StoreServer(Store())
    result = server.call("ws.create", {"title": "Note", "body": "b", "kind": "note"})
    assert not result.is_error
    block = result.meta["rippleback"] if result.meta else {}
    assert block["writes"] and {e["kind"] for e in block["events"]} == {"write"}
    bad = server.call("ws.create", {"title": "Note", "body": "b", "kind": "poem"})
    assert bad.is_error


def test_the_calculator_does_arithmetic_and_nothing_else() -> None:
    assert calc_eval("2,450 * 0.18")["result"] == 441
    assert calc_eval("max(3, 9) + sqrt(16)")["result"] == 13
    assert calc_eval("12*249.50 + 7*99.99 + 30*15.25")["result"] == 4151.43
    for hostile in ("__import__('os').system('x')", "open('f')", "9**9**9", "1/0", "x + 1"):
        with pytest.raises(StoreError):
            calc_eval(hostile)
    stats = calc_stats([120, 340, 275, 410, 95])
    assert stats["mean"] == 248 and stats["max"] == 410 and stats["median"] == 275
    with pytest.raises(StoreError):
        calc_stats(["a"])  # type: ignore[list-item]


def test_a_long_answer_still_ends_the_task_with_json_that_parses_and_keeps_the_record_list() -> (
    None
):
    from agents.network.tasks import DETAIL_LIMIT, _detail

    answer = "word " * 600 + "\n\nRecorded by the system: ws.create workspace_doc:memo."
    text = _detail("done", answer)
    parsed = json.loads(text)
    assert len(text) <= DETAIL_LIMIT and parsed["outcome"] == "done"
    assert parsed["answer"].endswith("workspace_doc:memo.") and "[...]" in parsed["answer"]
    short = json.loads(_detail("done", "All done."))
    assert short["answer"] == "All done."
