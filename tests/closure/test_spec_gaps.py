"""Counterexamples where closure_spec.md (the frozen contract this engine is built from) is
unsound or not minimal against the counterfactual oracle.

Each is an xfail against the spec *as frozen when W06 started*. The theory work item T01 has since
proved the same gaps (findings F2, F9) and a contract revision (C01) is landing the fixes; where a
finding maps to a T01 label it is named below. These stay as expected failures until the revised
`closure_spec.md` is merged and this engine implements it, at which point the two that C01 fixes
flip to XPASS (strict) and must be rewritten as the new positive vectors (X11, X12); the ones C01
does not address stay as documented caveats. The W06 report lists all three first.

The assertion in each test states the *sound* or *minimal* expectation, so the test fails today
(xfail) and will pass once the rule is corrected. Every log is schema-checked first, so these are
logs the contract allows, not malformed input.
"""

from __future__ import annotations

import pytest

from rippleback.closure import InMemoryLedgerView, closure

from .logbuilder import MUTABLE, LogBuilder
from .schema import schema_errors

INVOICE_MUTABLE = MUTABLE["invoice"]


def close(builder: LogBuilder, *roots: str) -> frozenset[str]:
    assert schema_errors(builder.events) == [], "the counterexample log must be schema-valid"
    return closure(roots, InMemoryLedgerView.from_bodies(builder.events)).refs


@pytest.mark.xfail(
    strict=True,
    reason="F2: R4(b) exempts immutable-field predicates, but a tainted create sets the immutable "
    "field itself, so the row's membership differs across runs and the query is under-tainted. "
    "C01 makes R4(b) fire for a tainted create/delete regardless of fields (vectors X11/X12).",
)
def test_f2_tainted_create_under_immutable_predicate_is_unsound() -> None:
    # A poisoned document drives the creation of an invoice. The immutable invoice_number the task
    # writes differs in the clean run, so a report that filters on invoice_number sees a different
    # row set. R4(a) misses it (the tainted version is absent from the real result) and R4(b) is
    # exempted (immutable field), so the reporter and its report escape the closure.
    b = LogBuilder()
    b.doc_get("t_inbox", ["document:d_poison"])  # 1: root read
    b.write("t_inbox", "version:v_inv_new", "invoice:INV9", op="create")  # 2: tainted create
    b.query("t_report", "invoice", ["invoice_number"], [], mutable=INVOICE_MUTABLE)  # 3: phantom
    b.write("t_report", "version:v_report", "report:RPT1", op="create")  # 4
    refs = close(b, "document:d_poison")
    # Sound requirement: the report reader differs in the counterfactual, so it must be in C.
    assert "task:t_report" in refs
    assert "version:v_report" in refs


@pytest.mark.xfail(
    strict=True,
    reason="Soundness gap for pre-existing version roots: R4(b) needs the root version's table and "
    "write position, but a version written before the exported log range appears in the view with "
    "neither, so no log-only closure (W06 or W10) can fire R4(b) for it. The spec is only "
    "well-defined when record-version roots are written within the log range.",
)
def test_preexisting_version_root_under_predicate_is_unsound() -> None:
    # The root is a record version written before the exported range, so the log never says which
    # table it belongs to. A later report query on that table over a mutable field would change its
    # result in the counterfactual, but the closure cannot connect the root to the query.
    b = LogBuilder()
    b.query("t_report", "invoice", ["status"], [], mutable=INVOICE_MUTABLE)  # 1
    b.write("t_report", "version:v_report", "report:RPT1", op="create")  # 2
    refs = close(b, "version:v_inv2_pre")
    assert "task:t_report" in refs


@pytest.mark.xfail(
    strict=True,
    reason="Minimality gap (not in T01's F-list): R4(b) fires whenever a predicate touches any "
    "mutable field and the table holds a tainted version, even when the predicate also pins an "
    "immutable field to a value the tainted row cannot have. The tainted row can then never enter "
    "the result under any consistent behaviour, so tainting the query is over-taint.",
)
def test_mixed_predicate_with_excluding_immutable_clause_is_not_minimal() -> None:
    # The tainted invoice keeps its immutable invoice_number (an update), which is 'other' than the
    # one the report pins. No consistent agent behaviour can bring the tainted row into a query for
    # a different invoice_number, so the report cannot change because of it: tainting it is not
    # minimal. The clean result row (v_clean_n) is a different invoice that does match.
    b = LogBuilder()
    b.read("t_match", ["version:v_inv9_0"], ["invoice:INV9"])  # 1: base read
    b.write("t_match", "version:v_status", "invoice:INV9", base="version:v_inv9_0")  # 2: root
    b.query(
        "t_report",
        "invoice",
        ["status", "invoice_number"],
        ["version:v_clean_n"],
        mutable=INVOICE_MUTABLE,
    )  # 3: mixed predicate; invoice_number pins a different row than INV9
    b.write("t_report", "version:v_report", "report:RPT1", op="create")  # 4
    refs = close(b, "version:v_status")
    # Minimal requirement: nothing the tainted row can do changes this report, so it stays out.
    assert "task:t_report" not in refs
    assert "version:v_report" not in refs
