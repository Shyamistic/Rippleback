"""Merkle roots and invariants against the contract fixtures."""

from __future__ import annotations

import json
from pathlib import Path

from rippleback.receipt.crypto import merkle_root
from rippleback.receipt.invariants import evaluate

FIXTURES = Path(__file__).resolve().parents[2] / "contracts" / "fixtures"


def test_merkle_roots_match_the_contract_vectors() -> None:
    data = json.loads((FIXTURES / "receipt" / "merkle_leaves.json").read_text("utf-8"))
    receipt = json.loads((FIXTURES / "receipt" / "receipt_inc_0007.json").read_text("utf-8"))
    assert merkle_root(data["clean_before"]) == receipt["clean_set_merkle"]["root_before"]
    assert merkle_root(data["clean_after"]) == receipt["clean_set_merkle"]["root_after"]
    assert merkle_root(data["repaired_after"]) == receipt["repaired_set_merkle"]["root"]
    assert merkle_root([]) == "0" * 64


def test_invariants_match_the_contract_vectors() -> None:
    defs = json.loads((FIXTURES / "invariants" / "invariants_finance.json").read_text("utf-8"))
    vectors = json.loads((FIXTURES / "invariants" / "invariant_vectors.json").read_text("utf-8"))
    for vector in vectors["vectors"]:
        rows = {table: list(records.values()) for table, records in vector["state"].items()}
        for definition in defs["invariants"]:
            expected = vector["expected"][definition["id"]]
            got = "pass" if evaluate(definition, rows) else "fail"
            assert got == expected, (vector["id"], definition["id"])
