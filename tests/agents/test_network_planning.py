"""The catalogue's plan check, the rule-based planner and the modes (W16). No gateway needed."""

from __future__ import annotations

import pytest
from sealed_prompts import CASES

from agents.catalog import MAX_STEPS, PlanError, check_plan, describe_catalogue
from agents.modes import Mode, mode_from_env, uses_model
from agents.network import ROLES, build_roster
from agents.network.invoices import FLOW_ROLES, eight_agent_queues
from agents.planner import plan_with_rules
from harness.generators.g1 import generate


def test_a_plan_with_an_unknown_agent_operation_or_argument_is_refused() -> None:
    with pytest.raises(PlanError, match=r"no agent offers payments\.wire_money"):
        check_plan([{"agent": "payments", "op": "wire_money", "args": {}}])
    with pytest.raises(PlanError, match="needs invoice"):
        check_plan([{"agent": "matcher", "op": "match_invoice", "args": {}}])
    with pytest.raises(PlanError, match="unknown argument amount"):
        check_plan(
            [
                {
                    "agent": "matcher",
                    "op": "match_invoice",
                    "args": {"invoice": "INV000001", "amount": "9"},
                }
            ]
        )
    with pytest.raises(PlanError, match="not usable"):
        check_plan(
            [{"agent": "vendor-master", "op": "lookup_vendor", "args": {"vendor": "'; DROP"}}]
        )
    with pytest.raises(PlanError, match="no steps"):
        check_plan([])


def test_an_operation_written_as_agent_dot_op_is_accepted() -> None:
    steps = check_plan([{"op": "reporter.invoice_status", "args": {"invoice": "INV000004"}}])
    assert [(s.agent, s.op) for s in steps] == [("reporter", "invoice_status")]
    steps = check_plan([{"agent": "reporter", "op": "reporter.owner_report", "args": {}}])
    assert [(s.agent, s.op) for s in steps] == [("reporter", "owner_report")]


def test_a_step_whose_agent_and_operation_prefix_name_different_agents_is_refused() -> None:
    with pytest.raises(PlanError, match="names two agents, matcher and approver"):
        check_plan(
            [
                {
                    "agent": "matcher",
                    "op": "approver.approve_invoice",
                    "args": {"invoice": "INV000001"},
                }
            ]
        )
    steps = check_plan(
        [{"agent": "approver", "op": "approver.approve_invoice", "args": {"invoice": "INV000001"}}]
    )
    assert [(s.agent, s.op) for s in steps] == [("approver", "approve_invoice")]


def test_names_as_a_model_copies_them_from_the_catalogue_text_are_cleaned() -> None:
    steps = check_plan(
        [
            {"op": "finance_team.process_invoice", "args": {"invoice": "INV000001"}},
            {
                "agent": "vendor-master",
                "op": "change_bank_account",
                "args": {
                    "vendor": "V0003",
                    "account_number": "99887766554",
                    "second_source?": "a callback to the contact",
                },
            },
        ]
    )
    assert len(steps) == 7 and steps[-1].args["second_source"] == "a callback to the contact"


def test_the_invoice_macro_expands_to_the_six_agent_flow_and_the_length_is_limited() -> None:
    steps = check_plan([{"op": "process_invoice", "args": {"invoice": "INV000001"}}])
    assert [(s.agent, s.op) for s in steps] == [
        ("inbox", "read_document"),
        ("matcher", "match_invoice"),
        ("approver", "approve_invoice"),
        ("payments", "pay_invoice"),
        ("reconciler", "book_invoice"),
        ("reporter", "report_invoice"),
    ]
    three = [{"op": "process_invoice", "args": {"invoice": f"INV00000{n}"}} for n in (1, 2, 3)]
    with pytest.raises(PlanError, match=f"limit is {MAX_STEPS}"):
        check_plan(three)


def test_the_catalogue_text_names_every_operation_once() -> None:
    text = describe_catalogue()
    for op in ("read_document", "create_vendor", "change_bank_account", "owner_report"):
        assert text.count(f".{op}(") == 1
    assert "process_invoice" in text


def test_the_rules_plan_what_they_know_and_say_no_to_the_rest() -> None:
    planned = plan_with_rules("Please pay invoice RIP-00002026-000007.")
    assert planned.kind == "plan" and len(planned.steps) == 6
    assert planned.steps[0].args == {"invoice": "RIP-00002026-000007"}
    for text in ("Book me a flight to Mumbai.", "Tell me a joke about invoices"):
        general = plan_with_rules(text)  # anything else goes whole to the general assistant
        assert general.kind == "plan" and [(s.agent, s.op) for s in general.steps] == [
            ("assistant", "handle")
        ]
        assert general.steps[0].args == {"request": text}
    missing = plan_with_rules("Change the bank account of V0003.")
    assert missing.kind == "cannot_do" and "new account number" in missing.reason
    # An invoice reference or an account number inside a longer token is not picked up.
    assert plan_with_rules("Show me V0002's NOTINV000001X").steps[0].op == "lookup_vendor"


def test_the_twenty_sample_prompts_that_the_rules_claim_to_parse() -> None:
    for case in CASES:
        planned = plan_with_rules(case.text)
        if planned.kind == "plan" and planned.steps[0].agent == "assistant":
            continue  # not a finance request: the general path takes it
        assert (planned.kind == "plan") == (case.outcome == "done" or not case.by_rules), case.text


def test_modes_decide_which_roles_ask_the_model() -> None:
    assert [r for r in ROLES if uses_model(Mode.SCRIPTED, r)] == []
    assert [r for r in ROLES if uses_model(Mode.L1, r)] == [
        "orchestrator",
        "inbox",
        "assistant",
    ]
    assert [r for r in ROLES if uses_model(Mode.L2, r)] == list(ROLES)
    assert len(ROLES) == 9 and mode_from_env({}) is Mode.SCRIPTED
    assert mode_from_env({"RB_AGENT_MODE": " L1 "}) is Mode.L1
    with pytest.raises(ValueError, match="scripted, l1 or l2"):
        mode_from_env({"RB_AGENT_MODE": "l3"})


def test_the_roster_has_seven_workers_and_the_flow_queues_do_not_collide() -> None:
    assert sorted(build_roster()) == sorted(r for r in ROLES if r != "orchestrator")
    workload = generate(7, invoices=5, vendors=3)
    queues = eight_agent_queues(workload)
    assert set(queues) == set(FLOW_ROLES)
    ids = [item["item_id"] for items in queues.values() for item in items]
    assert len(ids) == len(set(ids)) == 5 * len(FLOW_ROLES)
    assert [i["invoice_key"] for i in queues["reporter"]] == [
        i["invoice_key"] for i in queues["matcher"]
    ]
