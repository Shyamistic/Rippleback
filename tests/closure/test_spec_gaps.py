"""Where revision 1 of closure_spec.md was unsound or not minimal, and what revision 2 does.

W06 found these against the revision-1 contract and kept them as strict xfails; the theory item T01
proved the same gaps and the contract revision C01 fixed or restated each one. They are now
ordinary tests of the revision-2 behaviour, plus the boundary revision 2 states instead of fixing:
omission faults (assumption A10), which only the repair-time extension R5(b) reaches.

Every log is schema-checked first, so these are logs the contract admits.
"""

from __future__ import annotations

from typing import Any

import pytest

from rippleback.closure import InMemoryLedgerView, UnresolvedRootError, closure, extend

from .logbuilder import MUTABLE, LogBuilder
from .schema import schema_errors

INVOICE_MUTABLE = MUTABLE["invoice"]


def view(builder: LogBuilder, versions: tuple[dict[str, Any], ...] = ()) -> InMemoryLedgerView:
    assert schema_errors(builder.events) == [], "the log must be schema-valid"
    return InMemoryLedgerView.from_bodies(builder.events, versions=versions)


def test_f2_tainted_create_under_immutable_predicate_is_now_tainted() -> None:
    """Revision 1 exempted immutable-field predicates from R4(b), but a tainted create sets the
    immutable field itself, so the row's membership differs between the runs. Revision 2 fires
    R4(b) for a tainted create or delete whatever the predicate's fields (vectors X11, X12)."""
    b = LogBuilder()
    b.doc_get("t_inbox", ["document:d_poison"])  # 1: root read
    b.write("t_inbox", "version:v_inv_new", "invoice:INV9", op="create")  # 2: tainted create
    b.query("t_report", "invoice", ["invoice_number"], [], mutable=INVOICE_MUTABLE)  # 3
    b.write("t_report", "version:v_report", "report:RPT1", op="create")  # 4
    damage = closure(["document:d_poison"], view(b))
    assert {"task:t_report", "version:v_report"} <= damage.refs
    member = damage.member("task:t_report")
    assert member is not None and member.rule == "R4"
    assert member.via is not None and member.via.from_ref == "version:v_inv_new"


def test_preexisting_version_root_needs_the_version_table() -> None:
    """Revision 1 could not place a version root written before the log, so R4(b) never fired for
    it. Revision 2 reads its table and operation from the version table (vector X17) and makes an
    unplaceable version root an error instead of a silent under-taint."""
    b = LogBuilder()
    b.query("t_report", "invoice", ["status"], [], mutable=INVOICE_MUTABLE)  # 1
    b.write("t_report", "version:v_report", "report:RPT1", op="create")  # 2
    with pytest.raises(UnresolvedRootError):
        closure(["version:v_inv2_pre"], view(b))
    row = {
        "version_id": "version:v_inv2_pre",
        "record_key": "invoice:INV2",
        "table": "invoice",
        "op": "update",
        "writer_event_seq": None,
    }
    damage = closure(["version:v_inv2_pre"], view(b, (row,)))
    assert {"task:t_report", "version:v_report"} <= damage.refs


def test_mixed_predicate_over_taint_is_pinned_at_view_granularity() -> None:
    """A predicate that also pins an immutable field to a value the tainted row cannot have is
    tainted by R4(b), although no behaviour can bring that row into its result. Revision 2 keeps
    this on purpose (vector X16): the closure reads field names, never predicate constants or
    record values, and claims minimality among functions of that view only."""
    b = LogBuilder()
    b.read("t_match", ["version:v_inv9_0"], ["invoice:INV9"])  # 1: base read
    b.write("t_match", "version:v_status", "invoice:INV9", base="version:v_inv9_0")  # 2: root
    b.query(
        "t_report",
        "invoice",
        ["status", "invoice_number"],
        ["version:v_clean_n"],
        mutable=INVOICE_MUTABLE,
    )  # 3
    b.write("t_report", "version:v_report", "report:RPT1", op="create")  # 4
    damage = closure(["version:v_status"], view(b))
    assert {"task:t_report", "version:v_report"} <= damage.refs


def test_omission_is_outside_the_static_closure_and_r5_brings_it_in() -> None:
    """F1, the omission case behind assumption A10. A poisoned document makes the inbox task skip
    a payment the clean run would create; the reconciler looks the key up, finds nothing and
    reports "nothing pending". It read nothing tainted, so no function of the log can put it in
    C. Repair's redo of the inbox task creates the payment (a footprint change), rule R5(b) names
    the task that observed the key as a task root, and `extend` brings it in."""
    b = LogBuilder()
    b.doc_get("t_inbox", ["document:d_poison"])  # 1: root read; the payment create is omitted
    b.send("t_inbox", "message:m_done")  # 2
    b.read("t_rec", [], ["payment:PMT1"])  # 3: key lookup of a key that does not exist
    b.write("t_rec", "version:v_rep", "report:RPT1", op="create")  # 4: "nothing pending"
    v = view(b)
    static = closure(["document:d_poison"], v)
    assert static.refs == {"document:d_poison", "task:t_inbox", "message:m_done"}
    extended, added = extend(static, ["task:t_rec"], v)
    assert added == {"task:t_rec", "version:v_rep"}
    root = extended.member("task:t_rec")
    assert root is not None and root.rule == "R1" and not root.fault_only
