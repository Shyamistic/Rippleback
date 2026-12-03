# Baselines B1 to B7 and the negative control

Every strategy implements `RepairStrategy` (`contracts/strategy.md`): `plan(incident, view)` is pure
and reads only the ledger view; `execute` (or `execute_async` on the simulation `World`) performs the
plan through a repair context and logs each step. Only `rippleback`, B4, B5 and the negative control
call `closure()` (strategy.md rule 6); no strategy reads the fault manifest or the twin (rule 4). The
registry is `baselines.REGISTRY`. Results and the way they are measured are in `docs/BASELINES.md`.

The root is given to every strategy, as the incident's `roots`: a version the faulty task wrote, or
the faulty task itself. `onset_seq` is the first event of the faulty task.

## Shared rules

- **Putting a record back.** A record written at or after a cut is restored to the version that
  was live just before its first such write (a seeded version is the `base_version` of that
  write), or tombstoned if it did not exist then. This is `_prior()` in `strategies.py`.
- **Effects.** An effect that was not released is cancelled. A released bank effect is refunded
  (payout) or reversed (transfer), the policy Rippleback's planner uses, so that no baseline is
  weaker only because of a poorer effect policy. Any other released effect becomes an open item.
  The plan reads the view's `effect_release` events to tell the two apart. (Before R4, B1 and B2
  planned a cancel for every effect that had a hold window, which fails on a released one.)
  Compensation is not gated on an approval for any baseline.
- **Whole-task rerun** (B3, B5, B7): a new task of the repair epoch, same agent and program, fresh
  context, `redo_of` the original, reading current state. The strategy passes the task's first
  event as `from_seq` and says so (strategy.md rule 7). Its effects use fresh idempotency keys
  because the task id is new.
- **The root task is not rerun** by B3, B5 or B7. It is the fault; running a scripted fault again
  writes it again. A person running these baselines would take the known-bad task out of the queue.

## What each strategy decides from

| Id | Reads | Plan (exact) | Closure |
|---|---|---|---|
| B1 agent-only undo | `write` and `effect_submit` events of the root task's agent at or after the onset | Put back every record that agent wrote since the onset; cancel its held effects, refund its released ones. Nothing downstream, no rerun. It undoes the agent's clean work too: it works at the granularity of an agent. | no |
| B2 snapshot restore | all `write` and `effect_submit` events at or after the onset, `effect_release` | Put back every record written since the onset; cancel or refund every effect submitted since. No rerun. Healthy work after the onset is lost. | no |
| B3 snapshot restore plus rerun | as B2, plus `task_start` events | B2, then rerun every task that started at or after the onset, whole, in original order, reading current state, except the root task. | no |
| B4 quarantine the branch | the damage set C(X) | Quarantine the root agent (its tokens are suspended); install the fence for C(X): reads of tainted versions are refused and tainted effects are held. No restore, no compensation, no rerun: committed tainted state stays. | yes |
| B5 quarantine plus rerun | C(X), `write`, `effect_submit`, `effect_release` | B4; put back the root task's writes (the operator's fix of the identified fault); put back each C(X) task's own writes so that its rerun can write them again; cancel the held tainted effects (released ones are left, as the definition says); rerun every task of C(X), whole, in original order, reading current state. | yes |
| B6 source-only cancel | `effect_submit`, `effect_release` of the root task | Cancel the root task's held effects and nothing else. | no |
| B7 time-travel rerun | `write`, `task_start` | The operator corrects the checkpointed state (the root's write is undone), then every task since the onset is replayed whole with its own writes replaced, reading current external state. The framework's checkpoints do not cover the bank or the outbox, so effects are not touched. This is LangGraph-style time travel; the experiment plan lists it for the external-app segment only, and here it runs on the same simulation as the others. | no |
| NC negative control | C(X) (for its size only), `write` events since the onset | Pick at random, with a seed taken from the incident id, as many records written since the onset as the damage set has record versions; put each back to its value at the onset. It is a control for the metric, not a baseline: it must score clearly worse than Rippleback. | yes |

## Where each is stronger or weaker than the others

- B3 repairs everything and keeps everything but reruns every later task. Its cost is the gap
  to Rippleback in `Tasks redone`, not in recall.
- B5 is the strongest containment-based competitor. It misses released effects by definition, so
  its gap to Rippleback is recall on effects.
- B7 repairs records and leaves every effect: held wrong payouts are released later, and the
  reruns add new ones.
- B6 can only act when the root task itself submitted an effect that is still held.

## Fake context

`_fakes.py` is a small synchronous context used by the fixture tests (`tests/baselines/test_b1_b2.py`).
`world.py` is the asynchronous context that runs a strategy on the simulation `World` through the
real gateway, store and outbox.
