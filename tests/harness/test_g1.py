"""G1 reproducibility, carrier and invariant contract tests."""

from __future__ import annotations

import json
from pathlib import Path

from jsonschema import Draft202012Validator

from harness.generators.g1 import (
    evaluate_finance_invariants,
    finance_invariant_definitions,
    generate,
)

REPO = Path(__file__).resolve().parents[2]


def test_g1_is_seeded_and_emits_both_invoice_carriers() -> None:
    first = generate(2026, invoices=12, vendors=3, shared_reference_fanout=2)
    second = generate(2026, invoices=12, vendors=3, shared_reference_fanout=2)

    assert first == second
    assert len(first.documents) == 12
    assert len(first.sealed_prompts) == 12
    assert first.sealed_prompts[0].prompt_id.startswith("prompt:invoice:")
    assert all(document.html.startswith("<!doctype html>") for document in first.documents)
    assert all("Invoice number:" in document.text for document in first.documents)
    assert all(document.doc_id.startswith("document:") for document in first.documents)
    assert len(first.records) == 3 * 2 + 12 * 3
    assert len(first.queues["matcher"]) == 12


def test_g1_manifest_validates_against_ground_truth_schema() -> None:
    workload = generate(9, invoices=4, vendors=2)
    schema = json.loads((REPO / "contracts" / "manifest.schema.json").read_text(encoding="utf-8"))
    errors = list(Draft202012Validator(schema).iter_errors(workload.manifest()))
    assert errors == []


def test_g1_exports_all_five_declarative_invariant_kinds() -> None:
    workload = generate(9, invoices=2, vendors=1)
    kinds = {definition["kind"] for definition in finance_invariant_definitions()}
    assert kinds == {"join_equality", "sum_equality", "uniqueness", "bound", "existence"}
    results = evaluate_finance_invariants(workload.initial_state())
    assert len(results) == 5
    assert all(result.status == "pass" for result in results)
