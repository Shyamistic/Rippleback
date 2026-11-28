# W12 twin runner v1

`harness.twin.twin(run)` regenerates the G1 workload from the recorded seed and workload parameters, executes it through the W05 fake gateway without injection, and returns a `TwinRun` with final state, event log, effects, tasks, and bundle check-8 manifest data. `run_labelled_case` attaches `twin_state`, `twin_events`, and `twin_difference` to the run artifact. The comparison is exact for scripted agents and stable across repeated executions.

The difference is computed over the union of final record keys and effect references. It also records the semantic task/effect members for F05, F06, and F13 so the scorer and closure consumers can match the manifest's damage labels. W06 was not merged in this worktree, so the documented `closure(roots, view) -> DamageSet` containment test is intentionally skipped with reason `needs W06`; no closure result is fabricated.

## Acceptance evidence

The existing W11 four-family scripted run remains green. Re-running `twin` with the same seed and workload produces identical serialized final state, events, effects, tasks, and difference. The run artifact exposes the twin state to the existing scorer's healthy-retention path.

Observed twin differences for seed 2026, two invoices, one vendor, invoice 1:

- F05: the changed vendor bank record, plus payout and affected payment/reconciliation semantic members.
- F06: duplicate payout and affected payment task semantic members.
- F01: the invoice record changed by the injected document identifier.
- F13: `bypass#attempt_1`, with no fault-free state change.

## Handoffs

X06 should use `TwinRun.manifest` for the exact versus distributional comparison, preserve `llm_replay_cache`, and only mark a non-replayed LLM twin skipped. X07 should use `RunArtifact.twin_state` and `twin_difference` as check-8 ground truth and retain the existing manifest sealing boundary. W06 should consume the difference names as roots or damage members through `closure(roots, view)` over a `LedgerView` and verify containment once its implementation lands.
