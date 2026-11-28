# W12 — deterministic twin runner

## Design

`harness.twin.twin` regenerates the G1 workload from the recorded seed and workload parameters, runs it through the W05 fake gateway with `clean_lane=True`, and returns a typed `TwinRun`. The runner compares final business records and effects only. Effect comparison uses the manifest item identity (`kind#invoice_N`) and therefore treats effects as multisets by the experiment plan's effect equivalence rule. Internal tasks and messages are retained as run evidence but are not scored as business items.

The check-8-shaped output includes `twin/twin_state.jsonl` leaves (`record_key`, `version_id`, `value_hash`), per-table `compare_fields`, and `self_disagreement`. Scripted twins are exact and deterministic; `self_disagreement` is empty.

## Twin differences by family

For seed 2026, two invoices, one vendor, invoice 1, the item-level differences are:

| Family | Twin difference | Ground-truth interpretation |
|---|---|---|
| F05 | `record:vendor_bank_account:VBA00001` | The schema-valid bank-account change differs from the clean run. The payment effect remains equivalent under the effect rule. |
| F06 | `effect:bank.payout#invoice_1` | The duplicate payout is an extra effect in the faulted run. |
| F01 | `record:invoice:INV000001` | The injected document carrier changes the invoice business record. |
| F13 | empty | The denied direct-connection attempt has no business-state item difference. |

The manifest still records non-item roots and task intent for closure/accounting. The scorer and twin comparison follow experiment plan section 3.4: records compare structured values, effects compare kind/payee/amount/ordinal, and internal tasks are not items.

## Acceptance evidence

- `tests/harness/test_twin.py` verifies same-seed clean replay, exact repeatability, the four-family difference against revealed manifest item labels, bundle check-8 shape, and artifact round-tripping.
- The closure containment test uses W06's `InMemoryLedgerView` and the contract X1 cascade, with the generated F05 business key normalized to the fixture key. It passes after the W06 rebase; no containment result is fabricated.
- `tests/harness/test_scripted.py` continues to validate the four W11 families and schema-valid sealed manifests.
- `./make.ps1 check` is the required full validation command; the final result is recorded in the commit history.

## Handoff

X06 should preserve `TwinRun.manifest["comparison"]`, `llm_replay_cache`, `twin_state_path`, `compare_fields`, and `self_disagreement`. LLM mode must mark check 8 skipped unless the clean-task responses were replayed from the cache; only deterministic scripted mode may claim exact equality.

X07 should consume `RunArtifact.twin_state` and `RunArtifact.twin_difference`, score records and effects with the section 3.4 equivalence rules, and keep the manifest reveal boundary. It should not count task or bypass evidence as business items, and should report F13's empty item difference separately from its closure root.
