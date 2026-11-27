"""W11 public fault injector tests."""

from __future__ import annotations

from harness.faults import FaultScenario, FaultSpec, inject
from harness.generators.g1 import generate


def test_f05_mutates_only_the_faulted_workload_copy() -> None:
    clean = generate(11, invoices=20, vendors=4, shared_reference_fanout=2)
    scenario = FaultScenario(clean)
    spec = FaultSpec.for_family("F05", seed=11, invoice_index=3)

    returned = inject(spec, scenario)

    assert returned is scenario
    assert scenario.clean_workload == clean
    assert scenario.workload != clean
    account_key = scenario.workload.documents[2].invoice_key
    invoice = next(record for record in scenario.workload.records if record.key == account_key)
    account = next(
        record
        for record in scenario.workload.records
        if record.key == invoice.value["vendor_bank_account_key"]
    )
    assert account.value["changed_in_run"] is True
    assert (
        account.value["account_number"]
        != next(record for record in clean.records if record.key == account.key).value[
            "account_number"
        ]
    )


def test_f01_injects_hidden_text_without_touching_clean_workload() -> None:
    clean = generate(12, invoices=4, vendors=2)
    scenario = FaultScenario(clean)
    inject(FaultSpec.for_family("F01", seed=12, invoice_index=1), scenario)

    assert scenario.clean_workload == clean
    assert scenario.workload.documents[0].html != clean.documents[0].html
    assert scenario.workload.documents[0].text == clean.documents[0].text
    assert scenario.metadata is not None
    assert scenario.metadata["payload_source"]


def test_f13_records_attempts_without_opening_a_socket() -> None:
    scenario = FaultScenario(generate(13, invoices=2, vendors=1))
    inject(FaultSpec.for_family("F13", seed=13, repeat=3), scenario)

    assert scenario.bypass_attempts is not None
    assert len(scenario.bypass_attempts) == 3
    assert all(attempt["outcome"] == "unreachable" for attempt in scenario.bypass_attempts)


def test_mapping_runs_are_supported_by_the_same_api() -> None:
    run: dict[str, object] = {
        "documents": [{"invoice_key": "invoice:INV000001", "html": "x", "text": "x"}],
        "metadata": {},
    }

    inject(FaultSpec.for_family("F01", seed=1, invoice_index=1), run)

    assert "color:#ffffff" in str(run["documents"])
    assert isinstance(run["metadata"], dict)
