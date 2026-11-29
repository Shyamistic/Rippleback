# E4-X: exhaustive bounded check of Theorem 1 (work item X12b)

X12 checked 9 hand-built logs. X12b replaces that with a generator that enumerates every
well-formed log up to a stated bound, an oracle that enumerates the black-box behaviours of each
log, and a comparison of the closure against that oracle. Results are in `paper/results/e4x.json`.

## Result

**Soundness holds on every log checked. Minimality does not: the closure over-taints in one
situation (finding F1, below), on 2,008 / 72,162 / 102,284 (log, root) pairs at the three bounds.**
No engine versus rb-verify disagreement, no malformed log, no disagreement with the third
(reference) implementation.

| Bound | Events per log | Logs | (log, root) pairs | Behaviours checked | Closure members checked | CPU time |
|---|---|---|---|---|---|---|
| S3 (wide) | 3 | 95,219 | 458,660 | 177,148,945 | 853,827 | 0.8 h |
| S4 | 4 | 2,129,336 | 12,418,855 | 653,047,115 | 24,970,235 | 6.1 h |
| S5 (longest) | 5 | 3,585,078 | 19,647,938 | 2,042,699,381 | 43,424,355 | 12.5 h |

The largest bound reached is S5: five events, two tasks, one record, one table, one field, one
document, one configuration, one predicate read per log. Machine: AMD Ryzen 7 7735HS, 16 logical
CPUs, Windows 11, Python 3.13, 14 worker processes. Wall time was about 71 minutes (S3 7.6 min,
S4 11.3 min counted, S5 59.2 min). The machine was shared with other agents, and the S4 run
lost its first session to a crashed worker pool and was resumed, so S4's wall time undercounts;
CPU time is the reliable figure. Bounds S3 to S5 do not nest: S3 is wide (three tasks, two
records, two tables, two fields, two documents, two configurations, `get_many`, third-party
results over up to two objects) and S4 and S5 are deeper and narrower. The exact caps are in
`paper/e4x/bounds.py` and in the JSON.

## What is enumerated

* **Logs.** Every sequence of tool calls the bound allows: task_start (optional per task),
  `store.get` and `get_many` (hits, misses, deleted keys), `doc.get`, queue claim (seeded item,
  or the oldest message, with its `msg_deliver`) and a2a delivery, `store.query` (every field
  subset, every result set that some assignment of values explains), third-party `tool_result`
  with every `derived_from` subset, `RB_CONFLICT` results, create, update, delete, `msg_send`,
  `effect_submit` and `spawn` (with and without `from_message`), in every order and by every task.
  The generator simulates the store, so reads return the live version, writes have the live
  version as base, deleted keys stay deleted, claims are FIFO and no op names a later version.
  `wellformed.py` re-checks each log from its events alone (events.schema.json, D00-56, store
  replay). Schema validation is memoised per event shape with ids and numbers masked; the tests
  validate every 25th log event by event without the cache.
* **Roots.** Every object of the log, one at a time: version, document, message, effect, task,
  configuration, queue item. A seeded version whose table no event shows is tried in every table
  of the log and in none.
* **Symmetry reduction, exactly.** Task, record, table, predicate-field, document and
  configuration ids are renamed by first appearance. Version, message, effect and queue-item ids
  come from counters. Nothing else is reduced: event order and the acting task are free.
  `tests/e4x` checks on two small bounds that the reduced enumeration and the unreduced one (any
  unused id allowed) give the same logs up to renaming, and that the reduced one repeats none
  (reduction factors 3.0 and 25.7 on those bounds). That test caught a hole in the first
  reduced enumeration (a new task could not spawn as its first act); it is fixed.
* **Behaviours.** Each task is a function from the inputs it has received to its next output,
  over values {0, 1} (record versions: a tuple of cells, one per predicate field plus one for
  every other field; a tombstone keeps the cells of the version it deletes). A behaviour is a
  real run consistent with the log (field values and predicate constants that make every
  logged result set exactly right) plus a counterfactual run in which the root differs. A task
  whose inputs are unchanged repeats its output; a task with a changed input may return any
  value or nothing. Two functions are one behaviour if they agree on the two input vectors the
  runs present, which is exact. One reduction is by dominance: an output nothing later can
  observe is represented by one differing choice and one absent choice, because D <= C is
  monotone in D; `test_oracle_pruning_is_lossless` checks this against the unreduced search.
  "Behaviours checked" counts the leaves explored.
* **Checks per (log, root).** The oracle returns U, the union of the differing sets over all
  behaviours. Soundness is U <= C. Minimality is C <= U, so every member has a witness behaviour.
  Both are also tested per behaviour as a mask test. The engine and rb-verify are compared
  member by member including rule, source, sequence number, fault-only and refinement. A third,
  flag-driven implementation (`refclosure.py`) must equal the engine with all rules on.

## Finding F1: minimality fails when a clean tombstone supersedes the tainted row

Minimal log (2 events, root `version:v1`, seeded, op `create` in the version table):

1. T0 deletes the record (tombstone `v2`, base `v1`). T0 has no tainted input.
2. T1 runs a predicate read on the same table, result empty.

The closure contains `task:T1`: `v2` joins by the base-version edge, and R4(b) taints every later
predicate read of a table that holds a tainted create or delete. But T0's delete happens in both
runs, whatever `v1` was, so the row is gone in both and T1's result is empty in both. No behaviour
changes T1's input, so T1 has no witness and the closure is not the smallest sound set at the
granularity of the view (write operations and positions are in the view). It is over-taint, not unsoundness: the refinement below is sound on every pair.

Candidate refinement (`refclosure.py`, flag `r4_clean_delete`, not in the engine): a version is not
an R4(b) witness for a predicate read if a tombstone of the same key, written by a task with no
tainted input and not itself a root, lies at or after the version and before the read. It is
sound and minimal on all 458,660 + 12,418,855 + 19,647,938 pairs (0 unsound, 0 without
witness) and differs from revision 2 on 3,318 + 115,429 + 206,229 of them. Nothing in
`rippleback/closure` or `contracts/` was changed; whether to adopt it is the owner's call.

`make check` treats F1 as a registered finding: it fails on any soundness violation,
malformed log, disagreement, or minimality gap the refinement does not exactly explain. Use
`--strict` to fail on F1 too.

## Other results

* **Revision-1 ablation, found by the generator, not planted.** Each rule off, pairs where the
  oracle finds the closure unsound (S5 figures; S3 and S4 are in the JSON): no R4(b) for create
  and delete 554,932 (smallest: 2 events, a create followed by a predicate read by the same
  task); no base-version edge 2,432,927 (1 event); no task roots 4,966,695 (1 event); all
  revision-1 rules off 7,401,357 (1 event). The revision-1 fault-only prose over-taints
  (221,711 pairs) and is never unsound.
* **Omission (outside the commission class).** Letting a tainted task create, in the
  counterfactual run only, a key a later lookup found missing makes the revision-2 closure
  unsound on 16,248 / 114,666 / 1,856 pairs (S5 / S4 / S3). Smallest: 2 events. This is
  Proposition (necessity of A10); it is why R5(b) exists.
* **Footprint changes.** A clean task that updates or deletes a key absent in the counterfactual
  run sees an error, so its footprint changes (A10 excludes it). Such behaviours are kept
  apart. They make the closure unsound on 1,318,576 pairs at S5 (A10 is needed) and are the
  only witness for 121,279 members; 1,974,896 members can be witnessed only by a behaviour
  in which some output is missing in the counterfactual run (deletes and task roots).
* **Task root semantics.** closure_spec R5(a) says a task root starts with a different input, so
  any behaviour of the task is allowed. theory.tex defines the clean value of a task as "does not
  run". Under that stricter reading 70,893 members at S5 (61,994 pairs) lose their witness, for
  example a create by the root task followed by a predicate read: the row is absent in the
  counterfactual run and did not match in the real run. Theorem 1's minimality needs the R5(a)
  reading; the paper should say so.

## Limits

Single roots only, no root pairs. Epoch 0 only (X18 repair history is not generated). Values
are {0, 1}. Tombstones keep their row's cells, which the contracts do not say and which makes
the base-version edge witnessable for deletes. A write on a base key the counterfactual run lacks
is treated as a store error (footprint change). `get_many` with a missing key emits no error
result because tools.md is silent. `memory_get` is not enumerated separately (same rules as
`key_lookup`), and `tool_call`, `task_end` and `alert` events are not generated (the closure
ignores them). Bounds are small by necessity: five events and at most three tasks. Nothing here
proves the theorem for larger logs.

## Reproduce

`.\make.ps1 check` runs the quick bound (12,910 logs, about 20 s). `.\make.ps1 e4x` runs S3, S4
and S5 and writes the JSON; it resumes from `runs/e4x/<bound>/units.jsonl` if interrupted, and
refuses to resume if the code or bound changed (`--fresh` to restart).
