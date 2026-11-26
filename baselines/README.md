# baselines

One file per strategy, all implementing `RepairStrategy` from `contracts/strategy.md`. Each runs on
the same gateway and store as Rippleback, on its own fork of the database taken at the fence.

| id | Name | Status | Reads to decide | Work item |
|---|---|---|---|---|
| B1 | agent-only undo | not started | writes of the quarantined agent | W13 |
| B2 | snapshot restore, no rerun | not started | onset sequence number | W13 |
| B3 | snapshot restore plus rerun | not started | onset sequence number, tasks after onset | W20 |
| B4 | quarantine the branch | not started | closure (allowed) | W20 |
| B5 | quarantine plus rerun | not started | closure (allowed) | W20 |
| B6 | source-only cancel | not started | pending effects of the faulty action | W20 |
| B7 | time-travel rerun | not started | the external app's own checkpoints | W20 |

Fill in "Reads to decide" with the exact event kinds and queries when you implement the strategy. A
baseline that needs the damage set but is not marked `uses_closure` is a bug in the comparison, not
a convenience.
