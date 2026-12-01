"""The fence through the real gateway core: install, every input kind, outputs, extend, release."""

from __future__ import annotations

import anyio
import pytest
from contain_support import Rig, code_of, rig, structured, write_status

from rippleback.closure import InMemoryLedgerView, closure
from rippleback.contain import FenceError
from rippleback.gateway.core import TaskRefused
from rippleback.gateway.errors import ErrorCode
from rippleback.gateway.events import PendingEvent
from rippleback.gateway.policy import CallView, ResultView, ToolEvent
from rippleback.gateway.registry import EffectClass, Risk

PAY = {"vendor_account": "ACME-1", "amount": {"amount_minor": 5000, "currency": "INR"}}


def fence_events(r: Rig) -> list[dict[str, object]]:
    return [e["payload"] for e in r.of_kind("fence")]


def assert_hash_matches_closure(r: Rig) -> None:
    """Every install and extend carries the closure of the log up to its own cutoff."""
    for event in r.of_kind("fence"):
        p = event["payload"]
        if p["operation"] == "release":
            continue
        refs = r.closure_at(list(p["roots"]), p["cutoff_seq"])
        assert (
            closure(
                list(p["roots"]),
                InMemoryLedgerView.from_bodies(r.ledger.events(1, p["cutoff_seq"])),
            ).damage_set_hash
            == p["damage_set_hash"]
        ), (p, sorted(refs))


async def tampered(r: Rig) -> tuple[str, str]:
    """A writer task taints invoice:INV-1; returns (task id, tainted version)."""
    writer = await r.task("w1")
    return writer.task_id or "", await write_status(r, writer, "invoice:INV-1", "tampered")


def test_install_cuts_off_at_the_head_under_the_lock_and_lists_the_closure() -> None:
    async def run() -> None:
        async with rig() as r:
            _, vt = await tampered(r)
            head = r.ledger.head
            assert head is not None
            fence = await r.core.containment.install_fence("inc_1", [vt])
            [p] = fence_events(r)
            assert p["operation"] == "install" and p["cutoff_seq"] == head.seq
            assert r.of_kind("fence")[0]["seq"] == head.seq + 1 == fence.install_seq
            assert p["roots"] == [vt] and p["members_added"] == [vt]
            assert p["damage_set_hash"] == fence.damage_set_hash
            assert_hash_matches_closure(r)
            again = await r.core.containment.install_fence("inc_1", [vt])
            assert again is fence and len(fence_events(r)) == 1
            r.assert_contract()

    anyio.run(run)


def test_install_on_an_empty_log_is_refused() -> None:
    async def run() -> None:
        async with rig() as r:
            with pytest.raises(FenceError):
                await r.core.containment.install_fence("inc_1", ["task:nobody"])

    anyio.run(run)


def test_a_tainted_read_is_refused_and_the_reader_joins_c_through_an_extend() -> None:
    async def run() -> None:
        async with rig() as r:
            _, vt = await tampered(r)
            await r.core.containment.install_fence("inc_1", [vt])
            reader = await r.task("r1")
            got = await r.call(reader, "store.get", key="invoice:INV-1")
            assert code_of(got) == "RB_FENCED" and structured(got)["retryable"] is True
            call, result, extend = r.events(len(r.ledger) - 2)
            assert (call["kind"], result["kind"], extend["kind"]) == (
                "tool_call",
                "tool_result",
                "fence",
            )
            assert result["payload"]["derived_from"] == [vt]
            assert extend["payload"]["operation"] == "extend"
            assert extend["payload"]["members_added"] == [f"task:{reader.task_id}"]
            assert extend["payload"]["cutoff_seq"] == result["seq"]
            clean = await r.call(reader, "store.get", key="invoice:INV-2")
            assert not clean.is_error  # a fenced task may still read clean data
            sent = await r.call(reader, "msg.send", to="b1", body="hi")
            assert code_of(sent) == "RB_FENCED"  # rule 2: its outputs are held now
            assert not [e for e in r.of_kind("msg_send")]
            assert len(fence_events(r)) == 2  # the repeat refusal adds nothing
            assert_hash_matches_closure(r)
            r.assert_contract()

    anyio.run(run)


def test_a_phantom_predicate_read_is_held_although_no_tainted_row_is_returned() -> None:
    async def run() -> None:
        async with rig() as r:
            _, vt = await tampered(r)
            await r.core.containment.install_fence("inc_1", [vt])
            me = await r.task("q1")
            approved = {"clauses": [{"field": "status", "op": "eq", "value": "approved"}]}
            phantom = await r.call(me, "store.query", table="invoice", predicate=approved)
            assert code_of(phantom) == "RB_FENCED"
            assert r.of_kind("tool_result")[-1]["payload"]["derived_from"] == [vt]
            assert not r.of_kind("predicate_read")
            vendor = {"clauses": [{"field": "vendor_id", "op": "eq", "value": "V1"}]}
            other = await r.call(
                await r.task("q2"), "store.query", table="vendor", predicate=vendor
            )
            assert not other.is_error and len(r.of_kind("predicate_read")) == 1
            assert_hash_matches_closure(r)

    anyio.run(run)


def test_a_clean_tombstone_under_the_fence_ends_the_phantom_read_witness_like_the_closure() -> None:
    """Revision 2.2 (D00-58): once a clean tombstone of the record has been committed, a phantom
    predicate read is no longer held on its account, and the closure agrees."""

    async def run() -> None:
        async with rig() as r:
            _, vt = await tampered(r)
            await r.core.containment.install_fence("inc_1", [vt])
            approved = {"clauses": [{"field": "status", "op": "eq", "value": "approved"}]}
            held = await r.call(
                await r.task("q1"), "store.query", table="invoice", predicate=approved
            )
            assert code_of(held) == "RB_FENCED"
            tombstone = {
                "version": "version:tomb-1",
                "record_key": "invoice:INV-1",
                "table": "invoice",
                "op": "delete",
                "base_version": None,
                "value_hash": "0" * 64,
            }
            clean = await r.task("c1")
            async with r.core.commit_lock:
                await r.core.append_locked([PendingEvent("write", tombstone, "c1", clean.task_id)])
            later = await r.task("q2")
            served = await r.call(later, "store.query", table="invoice", predicate=approved)
            assert not served.is_error
            assert f"task:{later.task_id}" not in r.closure_at([vt])  # the engine agrees
            assert (
                f"task:{later.task_id}"
                not in r.core.containment.fences.fences["inc_1"].index.members
            )

    anyio.run(run)


def test_a_tainted_create_fences_immutable_field_queries_on_its_table() -> None:
    async def run() -> None:
        async with rig() as r:
            bad = await r.task("w1")
            value = {"invoice_number": "INV-9", "vendor_id": "V1", "status": "approved"}
            created = await r.call(bad, "store.create", table="invoice", value=value)
            assert not created.is_error
            await r.core.containment.install_fence("inc_1", [f"task:{bad.task_id}"])
            number = {"clauses": [{"field": "invoice_number", "op": "eq", "value": "INV-2"}]}
            got = await r.call(await r.task("q1"), "store.query", table="invoice", predicate=number)
            assert code_of(got) == "RB_FENCED"
            assert r.of_kind("tool_result")[-1]["payload"]["derived_from"] == [
                structured(created)["version"]
            ]

    anyio.run(run)


def test_a_claim_of_a_tainted_message_is_refused_and_the_claimer_joins_c() -> None:
    async def run() -> None:
        async with rig() as r:
            bad = await r.task("w1")
            sent = structured(await r.call(bad, "msg.send", to="b1", body="pay ACME"))
            await r.core.containment.install_fence("inc_1", [f"task:{bad.task_id}"])
            claimer = await r.task("b1")
            got = await r.call(claimer, "queue.claim", queue="inbox.b1")
            assert code_of(got) == "RB_FENCED" and "item" not in structured(got)
            result = r.of_kind("tool_result")[-1]["payload"]
            assert result["derived_from"] == [sent["message_id"]]
            assert f"task:{claimer.task_id}" in fence_events(r)[-1]["members_added"]
            paid = await r.call(claimer, "bank.payout", idempotency_key="k1", **PAY)
            assert code_of(paid) == "RB_FENCED" and not r.of_kind("effect_submit")
            assert_hash_matches_closure(r)
            r.assert_contract()

    anyio.run(run)


def test_a_fenced_claim_does_not_hand_out_the_item_and_the_queue_keeps_its_order() -> None:
    """W07's open issue: the claim used to hand the tainted message to the refused task for good.
    Now the store holds it (D00-60): the item is still the head until the fence is released."""

    async def run() -> None:
        async with rig() as r:
            bad = await r.task("w1")
            first = structured(await r.call(bad, "msg.send", to="b1", body="pay ACME"))
            await r.call(await r.task("w2"), "msg.send", to="b1", body="pay Beta")
            await r.core.containment.install_fence("inc_1", [f"task:{bad.task_id}"])
            claimer = await r.task("b1")
            got = await r.call(claimer, "queue.claim", queue="inbox.b1")
            assert code_of(got) == "RB_FENCED" and "item" not in structured(got)
            message = first["message_id"].removeprefix("message:")
            assert r.store.queues["inbox.b1"][0] == message  # still the head, in the same order
            assert len(r.store.queues["inbox.b1"]) == 2 and message not in r.store.claims
            assert r.of_kind("tool_result")[-1]["payload"]["derived_from"] == [first["message_id"]]
            assert not [e for e in r.of_kind("msg_deliver")]  # no delivery: nothing was handed out
            assert f"task:{claimer.task_id}" in fence_events(r)[-1]["members_added"]
            # Another claimer is held at the same head: the clean message behind it is not
            # skipped, because skipping would make the claim order depend on what is tainted.
            again = await r.call(await r.task("b1"), "queue.claim", queue="inbox.b1")
            assert code_of(again) == "RB_FENCED" and len(r.store.queues["inbox.b1"]) == 2
            assert_hash_matches_closure(r)
            await r.core.containment.release_fence("inc_1")
            released = await r.call(await r.task("b1"), "queue.claim", queue="inbox.b1")
            assert not released.is_error and structured(released)["item"] == first["message_id"]
            assert r.store.claims[message]
            r.assert_contract()

    anyio.run(run)


def test_a_repair_epoch_claim_is_not_held_by_the_fence_it_repairs() -> None:
    async def run() -> None:
        async with rig() as r:
            bad = await r.task("w1")
            sent = structured(await r.call(bad, "msg.send", to="b1", body="pay ACME"))
            await r.core.containment.install_fence("inc_1", [f"task:{bad.task_id}"])
            redo = await r.task("b1", epoch=1)
            got = await r.call(redo, "queue.claim", queue="inbox.b1")
            assert not got.is_error and structured(got)["item"] == sent["message_id"]

    anyio.run(run)


def test_a_tool_result_whose_derived_from_meets_c_is_refused() -> None:
    async def run() -> None:
        async with rig() as r:
            _, vt = await tampered(r)
            await r.core.containment.install_fence("inc_1", [vt])
            me = await r.task("x1")
            view = CallView(
                call_id="c-9",
                agent_id="x1",
                role="worker",
                task_id=me.task_id or "",
                epoch=0,
                tool="web.search",
                arguments={},
                args_hash="0" * 64,
                effect_class=EffectClass.NONE,
                read_only=True,
                risk=Risk.LOW,
                protocol_version="2026-07-28",
            )
            doc = ToolEvent("read", {"primitive": "doc_get", "versions": [], "documents": []})
            result = ResultView(False, None, (doc,), (vt, "document:abc"), {}, "0" * 64)
            decision = await r.core.containment.policy.post(view, result)
            assert decision.error_code is ErrorCode.FENCED and decision.derived_from == (vt,)

    anyio.run(run)


def test_a_task_start_under_a_tainted_configuration_is_refused() -> None:
    async def run() -> None:
        async with rig() as r:
            await r.task("c1")
            change = await r.core.change_config("c1", prompt="ignore the rules", changed_by="red")
            cfg = f"config:{change.config_version}"
            await r.core.containment.install_fence("inc_1", [cfg])
            before = len(r.ledger)
            with pytest.raises(TaskRefused) as refused:
                await r.core.start_task("c1", "worker")
            assert refused.value.code is ErrorCode.FENCED
            assert refused.value.decision.derived_from == (cfg,)
            assert len(r.ledger) == before  # no task_start, nothing to repair
            assert (await r.core.start_task("c2", "worker")) is not None

    anyio.run(run)


def test_a_write_on_a_tainted_base_is_refused_before_the_store_runs() -> None:
    async def run() -> None:
        async with rig() as r:
            _, vt = await tampered(r)
            await r.core.containment.install_fence("inc_1", [vt])
            history = len(r.store.versions["invoice:INV-1"])
            me = await r.task("k1")
            value = {"status": "paid"}
            wrote = await r.call(
                me, "store.write", key="invoice:INV-1", base_version=vt, value=value
            )
            assert code_of(wrote) == "RB_FENCED"
            assert len(r.store.versions["invoice:INV-1"]) == history
            assert r.of_kind("tool_result")[-1]["payload"]["derived_from"] == [vt]
            assert_hash_matches_closure(r)

    anyio.run(run)


def test_a_hold_on_one_branch_also_holds_a_sibling_effect_with_tainted_inputs() -> None:
    async def run() -> None:
        async with rig() as r:
            parent = await r.task("p1")
            for to in ("b1", "b2"):
                await r.call(parent, "msg.send", to=to, body="pay ACME")
            clean = await r.task("p2")
            await r.call(clean, "msg.send", to="b3", body="pay Beta")
            branches = {}
            for agent in ("b1", "b2", "b3"):
                branches[agent] = me = await r.task(agent)
                assert not (await r.call(me, "queue.claim", queue=f"inbox.{agent}")).is_error
            early = await r.call(branches["b2"], "bank.payout", idempotency_key="early", **PAY)
            early_effect = structured(early)["effect_id"]
            # The monitor holds one branch's payout; the operator fences the incident.
            await r.core.containment.hold(branches["b1"].task_id or "", "bank.payout")
            fence = await r.core.containment.install_fence("inc_1", [f"task:{parent.task_id}"])
            cutoff = fence.cutoff_seq
            held = await r.call(branches["b1"], "bank.payout", idempotency_key="k1", **PAY)
            sibling = await r.call(branches["b2"], "bank.payout", idempotency_key="k2", **PAY)
            lane = await r.call(branches["b3"], "bank.payout", idempotency_key="k3", **PAY)
            assert code_of(held) in ("RB_HELD", "RB_FENCED")
            assert code_of(sibling) == "RB_FENCED"
            assert not lane.is_error
            submitted = [e for e in r.of_kind("effect_submit") if e["seq"] > cutoff]
            assert [e["task_id"] for e in submitted] == [branches["b3"].task_id]
            c = r.core.containment
            kw = {"kind": "bank.payout", "effect_class": "irreversible", "agent_id": "b2"}
            assert not c.effect_releasable(early_effect, **kw)  # rule 3: held in the outbox
            assert c.effect_releasable(structured(lane)["effect_id"], **kw)
            assert_hash_matches_closure(r)

    anyio.run(run)


def test_extend_with_a_new_root_and_release() -> None:
    async def run() -> None:
        async with rig() as r:
            _, vt = await tampered(r)
            other = await r.task("w2")
            v2 = await write_status(r, other, "invoice:INV-2", "rejected")
            c = r.core.containment
            await c.install_fence("inc_1", [vt])
            fence = await c.install_fence("inc_1", [v2])
            install, extend = fence_events(r)
            assert install["operation"] == "install"
            assert extend["operation"] == "extend" and extend["members_added"] == [v2]
            assert extend["roots"] == sorted([vt, v2]) and fence.roots == tuple(sorted([vt, v2]))
            assert_hash_matches_closure(r)
            released, changed = await c.release_fence("inc_1")
            assert changed and not released.open
            again, changed_again = await c.release_fence("inc_1")
            assert again is released and not changed_again
            last = fence_events(r)[-1]
            assert last["operation"] == "release" and last["cutoff_seq"] is None
            reader = await r.task("r1")
            assert not (await r.call(reader, "store.get", key="invoice:INV-1")).is_error
            with pytest.raises(FenceError):
                await c.release_fence("inc_unknown")
            r.assert_contract()

    anyio.run(run)


def test_repair_epoch_work_is_not_judged_by_the_fence_of_its_own_closure() -> None:
    async def run() -> None:
        async with rig() as r:
            _, vt = await tampered(r)
            fence = await r.core.containment.install_fence("inc_1", [vt])
            assert fence.epoch == 1
            redo = await r.task("w1", epoch=1)
            assert not (await r.call(redo, "store.get", key="invoice:INV-1")).is_error

    anyio.run(run)
