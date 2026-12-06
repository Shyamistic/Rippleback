# E4-X: exhaustive bounded check of Theorem 1 (work item X12b)

X12 checked 9 hand-built logs. X12b replaces that with a generator that enumerates every
well-formed log up to a stated bound, an oracle that enumerates the black-box behaviours of each
log, and a comparison of the closure against that oracle. Results are in `paper/results/e4x.json` (revision 2.2, S3 to S5, written by the R11 re-run of 6 Dec 2026).

## Result (closure revision 2.2: V03 for S3 and S4, 30 Nov 2026; R11 re-run of S3, S4 and S5, 6 Dec 2026)
Revision 2.2 (decision D00-58) adopts the refinement that finding F1 suggested. On bounds S3, S4
and S5, run with `--strict` against the engine, rb-verify and `refclosure.py` all at revision 2.2:
**0 soundness violations, 0 minimality gaps, 0 engine/rb-verify disagreements, 0 reference-closure
disagreements, 0 malformed logs.** The S5 strict re-run was done by R11 on 6 Dec 2026 and is in the table;
the revision 2 figures of X12b are kept for comparison.
| Bound | Events | Logs | (log, root) pairs | Behaviours | Members, rev 2.2 | Members, rev 2 (X12b) | Gaps, rev 2.2 | Gaps, rev 2 | CPU | Wall |
|---|---|---|---|---|---|---|---|---|---|---|
| S3 (wide) | 3 | 95,219 | 458,660 | 177,148,945 | 850,321 | 853,827 | 0 | 2,008 | 0.86 h | 9.0 min (last 3 units, see below) |
| S4 | 4 | 2,129,336 | 12,418,855 | 653,047,115 | 24,844,016 | 24,970,235 | 0 | 72,162 | 8.34 h | 64.3 min |
| S5 (longest) | 5 | 3,585,078 | 19,647,938 | 2,042,699,381 | 43,188,096 | 43,424,355 | 0 | 102,284 | 11.50 h | 58.8 min |
Revision 2 over-taints 3,318 (S3) and 115,429 (S4) pairs that revision 2.2 does not; the
`revision_2` ablation (rule off) counts them, the smallest has 2 events, and none is unsound.
Revision 2.2 removes members only: 3,506 at S3 and 126,219 at S4. Both runs used 8 worker
processes at below-normal priority on a shared machine. The first S3/S4 process was killed
during S3 (1,450 of 1,453 units saved); the S3 wall time shown covers only the 3 units run after
the restart, so CPU time (3,079 s for S3, 30,036 s for S4) is the reliable figure. Logs, pairs and
behaviours equal X12b's because the enumeration and oracle did not change; only the closure under
test did. Omission-unsound pairs at S4 are 114,672 (114,666 under revision 2), since a smaller
closure leaves a few more omission cases outside it.
S5 re-run (R11, 6 Dec 2026): `.venv\Scripts\python.exe paper\e4x\checker.py --full --strict --write --workers 12` in the R11
worktree, at below-normal priority, with no Docker stack up. S3 and S4 were re-run from scratch in the same command (the saved
units were not in this checkout): S3 11.1 min wall, S4 36.1 min wall, S5 58.8 min wall (41,387 CPU seconds). All three at revision 2.2:
0 soundness violations, 0 minimality violations, 0 malformed logs, 0 engine/rb-verify disagreements, 0 reference-closure
disagreements. `paper/results/e4x.json` now holds this revision 2.2 run, S3 to S5. The S4 and S3 member counts match the
earlier V03 run (24,844,016 and 850,321). The 8-worker S3/S4 wall times quoted above belong to the earlier V03 run; the 12-worker
wall times of this run are the ones in this paragraph.
Machine: AMD Ryzen 7 7735HS, Windows 11, Python 3.13. Bounds S3 to S5 do not nest: S3 is wide
(three tasks, two records, two tables, two fields, two documents, two configurations, `get_many`,
third-party results over up to two objects) and S4 and S5 are deeper and narrower. The exact caps
are in `paper/e4x/bounds.py` and in the JSON.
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

## Finding F1, resolved in revision 2.2
Minimal log (2 events, root `version:v1`, seeded, op `create` in the version table):
1. T0 deletes the record (tombstone `v2`, base `v1`). T0 has no tainted input.
2. T1 runs a predicate read on the same table, result empty.
Revision 2 put `task:T1` in the closure: `v2` joins by the base-version edge, and R4(b) taints
every later predicate read of a table that holds a tainted create or delete. But T0's delete
happens in both runs, whatever `v1` was, so the row is gone in both and T1's result is empty in
both. No behaviour changes T1's input, so T1 had no witness and the closure was not the smallest
sound set at the granularity of the view (write operations and positions are in the view). It was
over-taint, not unsoundness.
Revision 2.2 (`contracts/closure_spec.md` R4(b), decision D00-58) ignores a witness version when an
epoch-0 tombstone of the same key lies at or after it and before the read, its write event is not
tainted and its version is not a root. This is the rule the X12b run called `r4_clean_delete`; it
was exact on all 458,660 + 12,418,855 + 19,647,938 pairs of X12b, and the V03 re-run of S3 and S4
reproduces that with the engine and rb-verify implementing it (S5 pending). The vectors `X19` (the
2-event log, T1 out), `X20` (a tainted tombstone, T1 stays in) and `X21` (a tombstone of another
key, or after the query, does not supersede) pin it, and `tests/e4x` runs them through the oracle.
Tombstones written in a repair epoch never supersede; the bounded check has no repair epochs, so
that choice is outside what was checked and errs towards keeping a member.
`make check` now runs the quick bound with `--strict`, and any minimality gap fails the run.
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
