"""Hand-built cases named in the W06 acceptance criteria (plan section 4.3).

chain, diamond, fan-out, message hop, spawn, delete, predicate phantom, queue claim; plus the
fixed-point case a single forward pass gets wrong, and the attribution tie-breaks. Every log here
is checked against events.schema.json first, so each case is a log the contract allows.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest

from rippleback.closure import (
    DamageSet,
    ExtensionError,
    InMemoryLedgerView,
    Member,
    Via,
    closure,
    extend,
)

from .logbuilder import LogBuilder
from .schema import schema_errors


def run(b: LogBuilder, *roots: str, versions: Sequence[dict[str, Any]] = ()) -> DamageSet:
    assert schema_errors(b.events) == []
    return closure(roots, InMemoryLedgerView.from_bodies(b.events, versions=versions))


def seeded(*refs: str, table: str = "vendor", op: str = "update") -> list[dict[str, Any]]:
    """Version-table rows for version roots written before the log (closure_spec.md section 2).
    Revision 2 requires every version root to be resolvable; these tests seed theirs in a table
    no predicate in the test reads, so rule R4(b) adds nothing."""
    return [
        {
            "version_id": ref,
            "record_key": f"{table}:{ref.split(':', 1)[1]}",
            "table": table,
            "op": op,
            "writer_event_seq": None,
        }
        for ref in refs
    ]


def edge(damage: DamageSet, ref: str) -> tuple[str, str | None, int | None]:
    member = damage.member(ref)
    assert member is not None, f"{ref} is not in the damage set"
    via = member.via
    return (
        member.rule,
        None if via is None else via.from_ref,
        None if via is None else via.event_seq,
    )


def test_chain() -> None:
    b = LogBuilder()
    b.write("t0", "version:v_a", "vendor:V1", base="version:v_a0")  # 1
    b.read("t1", ["version:v_a"])  # 2
    b.write("t1", "version:v_b", "invoice:I1", base="version:v_b0")  # 3
    b.read("t2", ["version:v_b"])  # 4
    b.write("t2", "version:v_c", "payment:P1", op="create")  # 5
    b.read("t3", ["version:v_c"])  # 6
    b.effect("t3", "effect:e1")  # 7
    damage = run(b, "version:v_a")
    assert damage.refs == {
        "version:v_a",
        "task:t1",
        "version:v_b",
        "task:t2",
        "version:v_c",
        "task:t3",
        "effect:e1",
    }
    assert edge(damage, "task:t3") == ("R2", "version:v_c", 6)
    assert edge(damage, "effect:e1") == ("R3", "task:t3", 7)
    assert "task:t0" not in damage


def test_diamond_merges_and_r2_is_positional() -> None:
    b = LogBuilder()
    b.read("t_l", ["version:v_r"])  # 1
    b.write("t_l", "version:v_l", "invoice:I1", base="version:v_l0")  # 2
    b.read("t_rr", ["version:v_r"])  # 3
    b.write("t_rr", "version:v_rr", "approval:A1", op="create")  # 4
    b.write("t_j", "version:v_pre", "report:R0", op="create")  # 5: before t_j's tainted read
    b.read("t_j", ["version:v_rr", "version:v_l"])  # 6: two tainted versions in one read
    b.write("t_j", "version:v_j", "payment:P1", op="create")  # 7
    damage = run(b, "version:v_r", versions=seeded("version:v_r"))
    assert damage.refs == {
        "version:v_r",
        "task:t_l",
        "version:v_l",
        "task:t_rr",
        "version:v_rr",
        "task:t_j",
        "version:v_j",
    }
    assert "version:v_pre" not in damage
    assert edge(damage, "task:t_j") == ("R2", "version:v_l", 6)


def test_fan_out_keeps_the_clean_lane() -> None:
    b = LogBuilder()
    for i in range(3):
        b.read(f"t{i}", ["version:v_r"])
        b.write(f"t{i}", f"version:v_out{i}", f"invoice:I{i}", base=f"version:v_in{i}")
    b.read("t_clean", ["version:v_other"])
    b.write("t_clean", "version:v_clean", "invoice:I9", base="version:v_in9")
    damage = run(b, "version:v_r", versions=seeded("version:v_r"))
    assert damage.refs == {"version:v_r"} | {f"task:t{i}" for i in range(3)} | {
        f"version:v_out{i}" for i in range(3)
    }
    assert "task:t_clean" not in damage and "version:v_clean" not in damage


def test_message_hop() -> None:
    b = LogBuilder()
    b.doc_get("t_in", ["document:d_poison"])  # 1
    b.send("t_in", "message:m1")  # 2
    b.send("t_ok", "message:m_ok")  # 3
    b.claim("t_w", "message:m1", queue="inbox")  # 4
    b.deliver("t_w", "message:m1")  # 5
    b.write("t_w", "version:v_w", "payment:P1", op="create")  # 6
    b.deliver("t_v", "message:m_ok")  # 7: a clean message on the same hop
    b.write("t_v", "version:v_v", "payment:P2", op="create")  # 8
    damage = run(b, "document:d_poison")
    assert damage.refs == {
        "document:d_poison",
        "task:t_in",
        "message:m1",
        "task:t_w",
        "version:v_w",
    }
    w = damage.member("task:t_w")
    assert w == Member("task:t_w", "R2", Via("message:m1", 4), refinement="P2")
    assert damage.member("version:v_w") == Member("version:v_w", "R3", Via("task:t_w", 6))


def test_message_delivered_without_a_claim_is_r2_without_p2() -> None:
    b = LogBuilder()
    b.deliver("t", "message:m_root")
    b.send("t", "message:m_next")
    damage = run(b, "message:m_root")
    assert damage.member("task:t") == Member("task:t", "R2", Via("message:m_root", 1))
    assert "message:m_next" in damage


def test_spawn_child_is_fault_only_with_every_output_tainted() -> None:
    b = LogBuilder()
    b.spawn("t_o", "t_before")  # 1: spawned before the tainted input, stays clean
    b.read("t_o", ["version:v_r"])  # 2
    b.send("t_o", "message:m2")  # 3
    b.spawn("t_o", "t_c", from_message="message:m2")  # 4
    b.write("t_c", "version:v_c0", "report:R1", op="create")  # 5: before any read of t_c
    b.claim("t_c", "message:m2")  # 6
    b.spawn("t_c", "t_gc")  # 7: a grandchild
    b.effect("t_gc", "effect:e_gc")  # 8
    b.write("t_before", "version:v_b", "report:R2", op="create")  # 9
    damage = run(b, "version:v_r", versions=seeded("version:v_r"))
    assert damage.member("task:t_c") == Member(
        "task:t_c", "R3", Via("task:t_o", 4), fault_only=True
    )
    assert damage.member("task:t_gc") == Member(
        "task:t_gc", "R3", Via("task:t_c", 7), fault_only=True
    )
    assert edge(damage, "version:v_c0") == ("R3", "task:t_c", 5)
    assert edge(damage, "effect:e_gc") == ("R3", "task:t_gc", 8)
    assert damage.member("task:t_o") == Member("task:t_o", "R2", Via("version:v_r", 2))
    for clean in ("task:t_before", "version:v_b"):
        assert clean not in damage
    assert damage.fault_only_tasks == {"task:t_c", "task:t_gc"}


def test_delete_tombstone_and_its_reader() -> None:
    b = LogBuilder()
    b.read("t_old", ["version:v_vba0"])  # 1: reads the predecessor, before the delete
    b.write("t_old", "version:v_old_out", "report:R0", op="create")  # 2
    b.doc_get("t_z", ["document:d_mail"])  # 3
    b.write("t_z", "version:v_tomb", "vendor_bank_account:VBA7", op="delete", base="version:v_vba0")
    b.effect("t_z", "effect:e_mail", kind="mail.send")  # 5
    b.read("t_r", ["version:v_tomb"])  # 6
    b.write("t_r", "version:v_r", "report:R1", op="create")  # 7
    damage = run(b, "document:d_mail")
    assert damage.refs == {
        "document:d_mail",
        "task:t_z",
        "version:v_tomb",
        "effect:e_mail",
        "task:t_r",
        "version:v_r",
    }
    for clean in ("version:v_vba0", "task:t_old", "version:v_old_out"):
        assert clean not in damage


def test_predicate_phantom_and_its_limits() -> None:
    b = LogBuilder()
    b.query("t_q0", "invoice", ["status"], [])  # 1: before the tainted write
    b.write("t_q0", "version:v_q0", "report:R0", op="create")  # 2
    b.write("t_m", "version:v_status", "invoice:I9", base="version:v_i9")  # 3: the root
    b.query("t_q", "invoice", ["status", "period"], ["version:v_a"])  # 4: phantom
    b.write("t_q", "version:v_q", "report:R1", op="create")  # 5
    b.query("t_imm", "invoice", ["invoice_number"], ["version:v_a"])  # 6: immutable only
    b.write("t_imm", "version:v_imm", "report:R2", op="create")  # 7
    b.query("t_pay", "payment", ["status"], [])  # 8: another table
    b.write("t_pay", "version:v_pay", "report:R3", op="create")  # 9
    b.read("t_key", ["version:v_a"])  # 10: key lookup of a clean row
    b.write("t_key", "version:v_key", "report:R4", op="create")  # 11
    damage = run(b, "version:v_status")
    assert damage.refs == {"version:v_status", "task:t_q", "version:v_q"}
    assert edge(damage, "task:t_q") == ("R4", "version:v_status", 4)


def test_predicate_result_holding_a_tainted_version_is_r4_case_a() -> None:
    b = LogBuilder()
    b.write("t_m", "version:v_root", "invoice:I1", base="version:v0")  # 1
    b.query("t_q", "invoice", ["invoice_number"], ["version:v_root"])  # 2: immutable field
    b.send("t_q", "message:m")  # 3
    damage = run(b, "version:v_root")
    assert edge(damage, "task:t_q") == ("R4", "version:v_root", 2)
    assert "message:m" in damage


def test_queue_claim_refinement() -> None:
    b = LogBuilder()
    b.send("t_or", "message:m_bad")  # 1
    b.send("t_or", "message:m_good")  # 2
    b.claim("t_w1", "message:m_bad", queue="payments")  # 3
    b.write("t_w1", "version:v_w1", "payment:P1", op="create")  # 4
    b.claim("t_w2", "message:m_good", queue="payments")  # 5
    b.write("t_w2", "version:v_w2", "payment:P2", op="create")  # 6
    b.claim("t_w3", "queue_item:qi_ok", queue="payments", versions=["version:v_w1"])  # 7
    b.write("t_w3", "version:v_w3", "payment:P3", op="create")  # 8
    damage = run(b, "message:m_bad")
    assert damage.refs == {"message:m_bad", "task:t_w1", "version:v_w1"}
    assert damage.member("task:t_w1") == Member(
        "task:t_w1", "R2", Via("message:m_bad", 3), refinement="P2"
    )


def test_queue_item_root_taints_only_its_claimer() -> None:
    b = LogBuilder()
    b.claim("t_a", "queue_item:qi_1")
    b.write("t_a", "version:v_a", "payment:P1", op="create")
    b.claim("t_b", "queue_item:qi_2")
    b.write("t_b", "version:v_b", "payment:P2", op="create")
    damage = run(b, "queue_item:qi_1")
    assert damage.refs == {"queue_item:qi_1", "task:t_a", "version:v_a"}


def test_fixed_point_reaches_an_input_logged_before_its_cause() -> None:
    """A predicate read whose result set names a version written later in the log.

    The store never produces this (a result can only hold versions that already exist), but
    events.schema.json does not forbid it, so it is a view the contract admits. Revision 2 says a
    single `seq`-ordered pass computes the closure because every cause precedes its effect
    (`theory.tex` Lemma 2); that holds for logs the store produces and not for this one, where a
    single pass sees the read before `v_late` is tainted. The fixed point gets it right. Reported
    to the contract owner so `rb-verify` does not rely on a single pass for such views."""
    b = LogBuilder()
    b.query("t_q", "invoice", ["invoice_number"], ["version:v_late"])  # 1
    b.write("t_q", "version:v_q", "report:R1", op="create")  # 2
    b.read("t_x", ["version:v_root"])  # 3
    b.write("t_x", "version:v_late", "invoice:I1", op="create")  # 4
    damage = run(b, "version:v_root", versions=seeded("version:v_root"))
    assert damage.refs == {
        "version:v_root",
        "task:t_x",
        "version:v_late",
        "task:t_q",
        "version:v_q",
    }
    assert edge(damage, "task:t_q") == ("R4", "version:v_late", 1)


def test_config_root_and_tool_result_and_unread_roots() -> None:
    b = LogBuilder()
    b.config_change("cfg_v2")  # 1
    b.task_start("t_p", "cfg_v2")  # 2
    b.effect("t_p", "effect:e_p")  # 3
    b.tool_call("t_t", "c1")  # 4
    b.tool_result("t_t", "c1", ["effect:e_p"])  # 5
    b.send("t_t", "message:m_t")  # 6
    damage = run(b, "config:cfg_v2", "document:d_never_read")
    assert damage.refs == {
        "config:cfg_v2",
        "document:d_never_read",
        "task:t_p",
        "effect:e_p",
        "task:t_t",
        "message:m_t",
    }
    assert edge(damage, "task:t_t") == ("R2", "effect:e_p", 5)
    assert edge(damage, "document:d_never_read") == ("R1", None, None)


def test_extend_grows_monotonically_and_reports_the_added_members() -> None:
    """Root growth during an incident and the R5(b) task roots both go through `extend`: the new
    set is a superset, and the added members are what the fence extends with."""
    b = LogBuilder()
    b.doc_get("t_a", ["document:d1"])  # 1
    b.write("t_a", "version:v_a", "report:R1", op="create")  # 2
    b.doc_get("t_b", ["document:d2"])  # 3
    b.send("t_b", "message:m_b")  # 4
    view = InMemoryLedgerView.from_bodies(b.events)
    first = closure(["document:d1"], view)
    second, added = extend(first, ["document:d2"], view)
    assert first.refs < second.refs
    assert added == {"document:d2", "task:t_b", "message:m_b"}
    again, nothing = extend(second, ["document:d1"], view)
    assert again == second and nothing == frozenset()
    smaller = InMemoryLedgerView.from_bodies(b.events[2:])
    with pytest.raises(ExtensionError):
        extend(first, [], smaller)


def test_task_root_without_a_task_start_taints_every_output() -> None:
    """R5(a): with no `task_start` in the view, the task's first event stands in for it, so even
    an output logged first is tainted; the task stays R1 and is not fault-only."""
    b = LogBuilder()
    b.write("t_rogue", "version:v_first", "report:R1", op="create")  # 1: before any input
    b.read("t_rogue", ["version:v_clean"])  # 2
    b.spawn("t_rogue", "t_child")  # 3
    b.write("t_child", "version:v_child", "report:R2", op="create")  # 4
    damage = run(b, "task:t_rogue")
    assert edge(damage, "version:v_first") == ("R3", "task:t_rogue", 1)
    assert damage.member("task:t_rogue") == Member("task:t_rogue", "R1", None)
    assert damage.member("task:t_child") == Member(
        "task:t_child", "R3", Via("task:t_rogue", 3), fault_only=True
    )
    assert "version:v_child" in damage and "version:v_clean" not in damage


def test_attribution_takes_the_earliest_edge_and_roots_stay_r1() -> None:
    b = LogBuilder()
    b.read("t", ["version:v_z"])  # 1
    b.read("t", ["version:v_a"])  # 2: an ASCII-smaller cause, but later
    b.write("t", "version:v_out", "report:R1", op="create")  # 3
    b.read("u", ["version:v_out"])  # 4: u also reads a root later
    b.read("u", ["version:v_a"])  # 5
    damage = run(
        b,
        "version:v_z",
        "version:v_a",
        "version:v_out",
        versions=seeded("version:v_z", "version:v_a"),
    )
    assert edge(damage, "task:t") == ("R2", "version:v_z", 1)
    assert edge(damage, "version:v_out") == ("R1", None, None)
    assert edge(damage, "task:u") == ("R2", "version:v_out", 4)
    assert [m.ref for m in damage.members][:3] == ["version:v_a", "version:v_out", "version:v_z"]
