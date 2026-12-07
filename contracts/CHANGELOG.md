# contracts/CHANGELOG.md — contract revisions and who must act

Newest first. A revision is approved by the owners named in `RULES.md` section 3. Each entry says
what changed and which work items must change code or tests because of it.

---
## ops_mcp.md OPS-22 amended, control API /incidents?limit and /reset body, R15, 8 Dec 2026
Decision D00-78. Sessions expire after 10 idle minutes; incidents are readable by every session; a refusal names the owner and the expiry. The control API's GET /incidents takes limit (default 100) and lists without building any closure; POST /reset takes bandoned (a list of {incident_id, session}) and writes one advisory alert per entry before the reset's floor. Who must act: the ops server and the gateway change together (done in R15); no other work item.

## events: `alert` events from the model reviewer, R14, 8 Dec 2026
Decision D00-77. With `RB_LLM_MONITOR=on` the monitor adds a model reviewer. Each review is one `alert` event: detectors `monitor.llm_review` (suspicious: soft, action `none`; malicious at or above the threshold: hard, action `quarantine`), `monitor.llm_review.benign` (a clean review: action `none`, left out of `get_alerts` and `list_risky_actions`), `monitor.llm_review.unavailable` and `monitor.reviewer_address` (soft, action `none`). No schema change: the events schema, the ledger's kind list, the bundle and the receipt are as they were. The bank-change state no longer treats the first account of a new vendor as a change. **Acts:** nobody; the flag is off by default.
## ops_mcp.md OPS-26: verify_receipt can return the bundle, R11, 7 Dec 2026
Decision D00-76. `verify_receipt` takes `include_bundle` and returns the bundle it checked. No change to the bundle, receipt or events schema. **Acts:** R11 (ops `verify_receipt`, `docs/TOOLS.md`, `scripts/verify_public.*`).
## ops_mcp.md OPS-25: list_risky_actions, R12, 7 Dec 2026
Decision D00-75. A thirtieth tool, `list_risky_actions`, and an advisory `alert` event when a tool is registered or an agent's configuration is changed. No change to the bundle, receipt or events schema. **Acts:** R12 (ops, control API route `GET /control/v1/risky-actions`, `docs/TOOLS.md`).

## bundle.md sections 1 and 5: the bundle's view starts at the incident, R12, 7 Dec 2026
Decision D00-74 (owner: Shyam). `events.jsonl` need not start at seq 1: the producer starts the view at
the oldest event the incident needs (an event of every root, the `task_start` of every task active
from there on, the `effect_submit` of every effect released or compensated from there on), and
`receipt.log_range.from_seq`, `chain.genesis_prev_hash` and `chain.event_count` follow. Section 5 gains
one sentence: bank entries made before the first event of the view are left out of `bank/statement.json`.
The text of `rb-verify` does not change (it already checks the chain from `log_range.from_seq`); a
verifier that did not need the whole log before still does not. **Acts:** R12 (receipt builder; test
`tests/repair/test_verify_scales.py`).

## bundle.md section 7.1: a task the redo cannot re-run is not_redone, R5b, 6 Dec 2026
Decision D00-73 (owner: Shyam), generalising D00-65. A task in the damage set that the redo path
could not re-run (an orchestrator or assistant task, a task of a kind the redo does not know, a redo
that was not served in time or ended as an error) no longer ends the repair with an error. It is a
`not_redone` entry in `tasks` with `redo_task: null`, `as_of_seq: null` and a note `not redone: <why>`;
every other step (restores, cancels, compensations, the other redos) still runs, and the receipt
passes `rb-verify`. `E_IMPLICIT_TASK` now means: an implicit task that is not `not_redone`, or a
`not_redone` entry without that note or with a redo. No schema field changes (`note` already exists).
Who acts: the container redo (`repair/containers.py`, done in R5b), the receipt builder (`receipt/builder.py`,
done), `rb-verify` (done in R5b, from this text only). Another verifier must do the same. No existing receipt
changes: none carries a `not_redone` entry for a task that is not implicit.
---
## bundle.md section 6.1: receipt freshness, R11, 6 Dec 2026
Decision D00-72 (owner: Shyam).
- `rb-verify` takes `--current-head SEQ:HASH` or `--fresh-from-witness` (with `--witness` and `--witness-pubkey`) and `--max-lag N`. It compares the receipt's `chain.head_seq` and `head_hash` with that reference and reports a top-level `freshness` object, outside the eight checks. A receipt more than N events behind the reference fails with `E_RECEIPT_STALE`; a same-`seq` hash that differs fails with `E_RECEIPT_FORK`; a reference older than the receipt fails with `E_RECEIPT_AHEAD` when the caller read it from the live ledger; a reference that cannot be authenticated fails with `E_FRESHNESS_UNVERIFIABLE`. A failed freshness result fails the verdict. The receipt, its schema and its signature are unchanged. A nonce challenge is not added (no second signature exists to carry it).
- The ops tool `verify_receipt` takes `max_lag_events` and `current_head` and returns `freshness` beside the checks (`ops_mcp.md` OPS-24). With `max_lag_events` alone, the reference is the live ledger head of the real-stack backend; the simulation has no live head and asks for `current_head`.
- Who acts: nothing. This is AgenTrust case 3 (an old signed receipt passing as current).
---
## ops_mcp.md OPS-23: the three scored times and a declared root, R9, 6 Dec 2026
Decision D00-71 (owner: Shyam).
- Incidents and the console API return `timings` (`t_identify_s`, `t_contain_s`, `t_recover_s`, `approval_wait_s`) and `verify_summary`, computed from ledger timestamps; `get_receipt` adds them as `ops_summary`. The receipt and its signature are unchanged.
- `rollback_agent` accepts `root` for a fault the monitor did not recognise; the control API gets `POST /control/v1/incidents/declare-root`. The receipt names the root as `named_by: operator`.
- Who acts: nothing. A document or email id from `upload_document` is not yet mapped to its `document:` reference, so such a root is given as the reference from the log.
---
## tools.md section 10: a call whose client gave up is recorded or has no effect, R2b, 6 Dec 2026
Decision D00-68 (owner: Shyam). A call whose client gave up either has no effect at all, or is fully recorded (its `tool_call`, its `write` and `effect_submit` events and its `tool_result`) before any later stop returns. Nothing commits after a hold, quarantine, freeze or halt returns. The gateway shields forward-and-commit from client cancellation and every stop drains such calls through the commit lock; the effect release loop fails closed on an outbox item with no `effect_submit` and raises an `alert` event (signal detector `gateway.unrecorded_effect`, action `none`, no schema change). Work items: any test that cancels a client call may now see the call complete after the client left; R4's `timeout_zombie` probe checks the restated invariant (docs/STOP_PROBES.md).

---
## ops_mcp.md OPS-22: judge sessions, limits and a guarded reset, R9, 6 Dec 2026
Decision D00-70 (owner: Shyam).
- Sessions are named from the transport and own what they start; a reset is refused, with a plain message, while another session has open work; each session has a request rate, a task count and a model budget. Per-session sandboxes were rejected: one stack per judge does not fit the 15 GB host that serves the endpoint.
- Who acts: R5b/R11 wire `rippleback/sessions.py` into `rippleback/ops` (the library and its tests are in; the wiring waits for R5b's merge).

---
## tools.md section 4.11 and the general assistant: any prompt works, R9, 6 Dec 2026
Decision D00-69 (owner: Shyam).
- `tools.md` section 4.11 adds eleven workspace tools to the store MCP server: `ws.create`, `ws.read`, `ws.update`, `ws.delete`, `ws.list`, `rec.put`, `rec.get`, `rec.list`, `rec.delete`, `calc.eval`, `calc.stats`. They are built from the store's own versioned operations, so they add no event kind and no closure rule; the gateway registry gives them the effect classes the section lists.
- The orchestrator's plan has a third outcome. A request that is not a finance operation goes whole to a new agent, `assistant`, instead of a bare `cannot_do`. Its refusal is `cannot_do` with an answer that says what was done instead; `limit_reached` is unchanged. The sealed task's result record gains `records_written`.
- The LLM proxy gains `RB_TASK_LLM_SPEND_CAP` (cents per task, 0 = off) and reports spend per task in its spend snapshot.
- A redo of a model-driven task is in distribution, not exact: the model may write a different document. A receipt over such a task claims what the repair restored and tombstoned, not that the redo is identical to the original.
- Who acts: R5b (ops: `submit_task` text, `docs/TOOLS.md`), R11 (the `assistant` role in the prod compose; the gateway's role list `KNOWN_AGENTS` in `control_ops.py` already has it).

---
## bundle.md section 4 and tools.md section 10: concurrent clean keys, and repair epochs outside a quarantine, R2b, 2 Dec 2026
Decisions D00-67 and D00-62 (owner: Shyam).
- D00-62, `bundle.md` section 4 and `receipt.schema.json`. Records that a clean lane writes while
  a repair runs ("concurrent keys") are defined, not silently dropped: they are left out of both
  clean sets and listed in the optional `clean_set_merkle.concurrent_keys`; a verifier derives the
  list from the bundle and requires it to match, and requires the clean files to hold every other
  clean key. Before this the builder left such records out without saying so (R1, issue 2), and a
  verifier could not tell that from a record the repair had hidden. Who acts: the receipt builder
  (done in R2b); `rb-verify` check 4 (done in R2b, from this text only); a receipt without the
  field is checked as before. The same change fixes check 8: a table with no `compare_fields`
  entry is compared on its whole value, as `bundle.md` section 7.3 says (the verifier compared an
  empty projection).
- D00-67, `tools.md` section 10. A task of a repair epoch (1 and above) is not stopped by a
  quarantine, a freeze or a safe-point halt of its agent: repair redoes the work of the agents it
  repairs, and the agent that caused the incident is usually the one quarantined. Only the
  gateway's repair code opens such a task (the agent endpoint never sets an epoch), its token is
  exempt from the suspension for that task alone, and the agent collects it with
  `POST /agents/<id>/redo`, which hands out only a grant the repair service queued for that agent.
  The repair tools stay refused to an epoch-0 task. Who acts: the gateway (done in R2b).
---

## bundle.md section 7.1: tasks that depend on an external task, R7a, 4 Dec 2026
Decision D00-65 (owner: Shyam). A task that read a tainted version written by an implicit task (or by another such task) is not redone and does not abort the repair: it is listed in `open_items` with `why` `depends on the output of an external task the owner must re-run`, `approval` `not_required`, and has no `tasks` entry and no `redo_task` step. New check 5 code `E_EXTERNAL_DEPENDENT`. No schema change. Who acts: the repair planner, executor and receipt builder (done in R7a: `repair/planner.py`, `executor.py`, `context.py`, `receipt/builder.py`); `rb-verify` (done in R7a, from this text only). Another implementation must do the same. An explicit-task bundle is unaffected.
---
## tools.md section 1.2: A2A mediation, R7a, 4 Dec 2026
Decision D00-64 (owner: Shyam). 	ools.md section 1.2 adds the agent endpoint routes `POST /agents/<sender>/a2a/<peer>` (an A2A 0.3 JSON-RPC `message/send` by the sender to the peer) and `GET /agents/<sender>/a2a/<peer>/card` (the peer's agent card with the gateway's URL). The request is mapped onto one `msg.send` call by the sender's identity through the one call path, so its events and the closure are those of a `msg.send` tool call. No schema changes. Who acts: the gateway (done in R7a: `rippleback/a2a`, a route in `agent_api.py`). Unsupported methods and part kinds answer a JSON-RPC error.
---
## bundle.md section 8: what `--witness URL` keeps and when it fails, R4, 4 Dec 2026
Decision D00-66 (owner: Shyam). The checkpoints a live witness host serves are filtered to the
bundle's gateway and `log_range`; an empty result, or a host that lacks a checkpoint the receipt
cites, fails check 1 with `E_WITNESS_MISMATCH`. Before this, a host answering with nothing turned
check 1 into "no witness checkpoints" with a warning, and a host that had signed past the bundle's
head failed an honest bundle. Act: `verify/` (done in R4); `rippleback/witness/` serves the format.
---
## tools.md section 1.1, events, receipt, bundle: implicit tasks for an unmodified external app, R7a, 4 Dec 2026
Decision D00-63 (owner: Shyam). `tools.md` section 1.1 defines an implicit credential (token claim
`mode: "implicit"`, issued by the control plane, sent as a bearer header, never in the URL) and one
task per session: the gateway starts it at the first `tools/list` or `tools/call` and ends it when
the token expires, after 120 s idle (`RB_IMPLICIT_IDLE_SECONDS`) or at shutdown. `events.schema.json`:
`task_start.mode` (`"implicit"`, absent otherwise); `tools/list` is logged as a `tool_call` and
`tool_result` pair. `receipt.schema.json`: task `disposition` gains `not_redone` (with an optional
`note`), `counts.tasks_not_redone` is optional. `bundle.md` section 7.1 adds `E_IMPLICIT_TASK` (an
implicit task in the damage set is `not_redone`, no other task is) and section 7.4 requires the
channels `external_app.model_calls` (A1) and `external_app.internal_state` (A2), observed, for every
agent with an implicit task, which makes the soundness class `unclaimed`.
Who acts: the gateway (done in R7a: `gateway/implicit.py`, hooks in `core.py`, `tokens.py`,
`mcp_server.py`, `control_api.py`, `agent_api.py`); the repair planner and the receipt builder
(done in R7a: `repair/planner.py`, `receipt/builder.py`); `rb-verify` (done in R7a, from this text
only). Another gateway or verifier implementation must do the same. No existing receipt changes: an
explicit-task bundle has no implicit task, so none of the new rules applies.
---
## console_api.md section 5: the live console API, R6, 3 Dec 2026

Decision D00-61 (owner: Agnibha). The console API is served by `rippleback/console_api` from the real
stack's control API or the simulation host. Incident `status` gains `open`, `contained`, `repairing`,
`repaired`; `stopwatch` may be null; `/baselines/{id}` returns executed B1 and B2 results with record keys;
new resources `/health`, `/containment`, `/events`, `/contain`, `/execute`, `/verify`, agent
`quarantine` and `release`; the stream sends `state` messages and, from the real gateway, events
without payload. Who acts: R2b and R5b, to serve `/control/v1/incidents`, `.../graph`, `.../receipt`,
`.../bundle` and `POST /agents/{id}/rollback` on the real gateway with the shapes of
`rippleback/repair/host.py`, so that `RB_CONSOLE_BACKEND=gateway` works; the ops server's
`RB_CONSOLE_API_URL` may point at this service for its read routes only.

---


## ops_mcp.md: decisions OPS-17 to OPS-21, the ops tools on the real stack, R5b, 2 Dec 2026
Owner: Shyam. No tool, argument or result shape changes. Section 9 gains five decisions about
`RB_OPS_BACKEND=gateway`: the real-stack label (OPS-17), what `reset_demo_data` restores and what it
keeps (OPS-18), damage graphs by incident (OPS-19), `compare_repair_strategies` as a plain note
(OPS-20) and the fault families with a surface (OPS-21). `rippleback/gateway/CONTROL_API.md` gains
section 3.2, the routes behind them. No D00 number: these are ops-level choices.

---
## tools.md addendum: a held queue item is not handed out, R2s, 1 Dec 2026

Decision D00-60 (owner: Shyam). `tools.md` section 4.7 gains a paragraph and section 3 notes that the
store can return `RB_FENCED` for `queue.claim`. While a fence stands, a claim whose head item is in C
is refused by the store with `RB_FENCED` (`derived_from` names the item), claims nothing and logs no
`queue_claim` read; the item stays queued, in order, until the fence is released. Before this the store handed the
item to the task and the fence refused the result, so the item stayed with that task (W07, limit 1).
Who acts: the gateway forwards the held items (done in R2s: `pipeline._forward`,
`Containment.claim_exclusions`); both store backends (done in R2s). Another tool server that serves
`queue.claim` must read `_meta.rippleback.fenced` the same way. The gateway still refuses a claim result
that arrives tainted, as before.

---
## tools.md addendum: repair role for the store's repair tools, R2s, 1 Dec 2026

Decision D00-59 (owner: Shyam). `tools.md` section 7 gains "Repair-only tools". `store.restore`,
`store.get_many_as_of` and `store.query_as_of` may be called only by a repair task: one whose token
`role` claim is `repair`, or any task of a repair epoch (1 and above), because a repair redoes a task as the original agent in the repair's epoch. Any other caller gets `RB_DENIED` (no new code), and the refused call is logged
like any denied call. Before this the tools were visible to every agent and nothing checked the role.
Who acts: the gateway (done in R2s: `gateway/repair_role.py`, the first hook of the policy chain);
the store's MCP adapter (done in R2s); the repair path already starts its task with role `repair`
(`repair/context.py`). The real-stack runs (R2b) must start the repair task with that role, start redo tasks in the repair epoch, and must
not issue either to an agent.

---
## ops_mcp.md addendum, R5a, 30 Nov 2026

`contracts/ops_mcp.md` section 9 gains OPS-14 to OPS-16 and the `get_job` status list gains
`awaiting_approval` (owner: Shyam). Who acts: the ops server (done in R5a); the real-gateway backend
(R5b) must report the same job states and serve `verify_receipt` through a bundle route.

---

## Revision 2.2 — V03, 30 Nov 2026

Decision D00-58, approved by Shyam on 30 Nov 2026. Source: finding F1 of the exhaustive check
X12b (`paper/e4x/SUMMARY.md`) and the candidate rule `r4_clean_delete` in `paper/e4x/refclosure.py`.
Rules R1 to R3 and R5 are unchanged.

### What changed

- `closure_spec.md`: R4(b) ignores a witness version that is *superseded before the query*: a
  tombstone of the same record key, written at or after the version and before the query, in
  epoch 0, by a write event that is not tainted, and whose version is not a root. Before 2.2 the
  closure put a task in C for a predicate read that no agent behaviour could change, once a clean
  tombstone had removed the tainted row (2-event minimal log; 2,008 / 72,162 / 102,284 (log, root)
  pairs at bounds S3 / S4 / S5 had a minimality gap, all of this kind). Section 1 (minimality), the
  pseudocode in section 5 and the vector list change with it. Vectors `X19` to `X21` are new.
- `fixtures/closure/closure_examples.json`: `X19_clean_tombstone_supersedes`,
  `X20_tainted_tombstone_still_taints`, `X21_other_key_and_later_tombstone`. X1 to X18 expect the same
  closures as before.
- The change only removes members, never adds one. The candidate rule is sound and exact against
  the E4-X oracle on all 32,525,453 (log, root) pairs of bounds S3, S4 and S5 in the X12b run.
  The V03 re-runs of S3 and S4 on the three implementations are in `paper/e4x/SUMMARY.md`.
- Tombstones written in a repair epoch (1 and above) never supersede. The bounded check generates
  epoch 0 only, so this choice stays on the safe side of what has been checked.

### Who must act

| Item | Must do |
|---|---|
| W06 closure | Done in V03: the engine implements the refined R4(b) and passes X1 to X21. |
| W10 verifier | Done in V03, written from the contract text alone; `rb-verify` passes X1 to X21 and agrees with the engine on every pair of the E4-X bounds. |
| `paper/e4x` | Done in V03: `refclosure.py` is revision 2.2, `--strict` fails on any minimality gap. |
| `paper/theory` | Not done. A later run must rewrite the minimality proof (the R4 phantom case) and the closure definition, and state the refined R4(b) and its monotonicity. |
| Receipts and bundles | Bundles of revision 2 name `@2`. A revision 2.2 closure can be smaller than revision 2's on the same log, so a receipt made by a revision 2 engine can fail check 3 against a 2.2 verifier. |

---

## Revision 2 — C01, 28 Nov 2026

Approved through the orchestrator by Shyam (events, tools, closure, receipt, strategy) and Agnibha
(bundle, manifest); the invariants schema and the console API change belong to the approved bundle
and approval-event items. Sources: the T01 report and
`paper/theory/theory.tex` section 10, the W10 and W15 reports, W06's three counterexamples and
W04b's `bank.transfer`. Decisions D00-32 to D00-55; `paper/theory/theory.tex` supersedes plan
sections 1.4 and 1.5 where they differ (D00-32). Revision 1 was the W00 set (D00-01 to D00-31).

### What changed

- `closure_spec.md`: soundness claimed over the commission-fault class (A10) and minimality at the
  granularity of the view; R3 defines fault-only by a tainted spawn and adds the base-version edge
  (repair writes exempt, restores via `restored_from`); R4(b) fires for a tainted create or delete
  whatever the fields; R5 makes task roots propagate and adds the repair-time extension; the view
  excludes the repair's own epoch and resolves pre-existing version roots from
  `state/versions.jsonl`; the one-pass reason is corrected; vectors X11 to X18.
- `events.schema.json`: `approval` event kind; `p_fence.cutoff_seq`; `p_write.restored_from`;
  `p_repair_step` `from_seq`, `redo_task`, `round` and the `extend` step; error results carry
  `derived_from`; reads list keys not found.
- `tools.md`: the fence (section 10); `derived_from` per error code; FIFO claim order (A9′);
  repair keys `rb-repair:<incident>:<epoch>:<task>:<k>` and `rb-comp:<incident>:<epoch>:<effect>`;
  hold windows from covering latency; stateful third-party tools; currency required (INR in G1);
  bank transfer, reversal and statement shapes.
- `receipt.schema.json`: `repair_epoch`, `soundness`, `named_by: "repair_extension"`, witness
  checkpoint `gateway_id`, effect `covered_at` and `covering_latency_seconds`,
  `unmediated_channels[].assumption`, `as_of_seq` as the suffix-redo start, twin classes and
  tolerance.
- `bundle.md`: witness trust root (`--witness-pubkey`); check 8 criterion and tolerance; invariant
  evaluation rules; soundness consistency; clean and repaired sets by record key; `op` in
  `state/versions.jsonl`; new codes `E_ROOT_UNRESOLVED`, `E_SOUNDNESS_MISMATCH`,
  `E_WITNESS_KEY_MISMATCH`, `E_WITNESS_SIGNATURE_INVALID`, `E_REDO_POSITION`,
  `E_COVERING_MISMATCH`, `E_IDEMPOTENCY_KEY`; contracts named `@2`.
- `invariants.schema.json` (new): field schemas for the five invariant kinds.
- `strategy.md`: `RepairContext.redo(specs)` replaces `redo_task(task, as_of_seq)`; `extend`;
  `Footprint`, `RedoSpec`, `RedoOutcome`, `VersionMeta`; `LedgerView.version` and `footprint`;
  rules 7 to 9 (suffix redo in event order, approval, R5 loop); repair keys.
- `console_api.md`: `POST /approve` returns the `approval` event's ts, seq and hash
  (`approval_event`).
- Fixtures: the event fixture has 17 events (approval at seq 9, fence `cutoff_seq` 7, redo steps
  with `from_seq`, restore with `restored_from`), new head `3b180144…`; the receipt fixture follows;
  `closure_examples.json` gains X11 to X18; new `invariants/invariants_finance.json` and
  `invariant_vectors.json`.
- Code changed in C01: the console recorded-run fake (`approval_event`); `rippleback/effects/`
  (currency required, no USD default); W05's invariant evaluator (integer sums, wrong-typed values
  fail instead of raising).

### Who must act

| Item | Must do |
|---|---|
| W06 closure | Implement the revised R3 (fault-only by tainted spawn, base-version edge, epoch-1+ exemption, `restored_from`), R4(b) for create and delete, R5(a) task roots, the epoch-scoped view and version table with `E_ROOT_UNRESOLVED`; pass X1 to X18; retire the three xfails: the create case is X11/X12, the pre-existing root is X17 (it needs the version table, else `E_ROOT_UNRESOLVED`), and the mixed predicate is X16, which decides the opposite of that test's assertion (the query stays tainted, D00-41); add `LedgerView.version` and `footprint`. |
| W07 fence | Build `tools.md` section 10: `cutoff_seq` under the commit lock, refuse tainted inputs of every kind and outputs of tasks with a tainted input, `RB_FENCED` with `derived_from`, extend on growth, release after verify. |
| W08 repair | Suffix redo with aligned interleaving (`RepairContext.redo`), R5(b) loop and `extend` steps, repair and compensation keys, approval gating, `restored_from` on restores, receipt-ready `as_of_seq` and `covered_at`. |
| W02 store and queue | FIFO claim order by enqueue position; `read` events for missing keys with `record_keys`; `op` and `writer_event_seq` in the version export. |
| W03 gateway | `derived_from` on error results per code; append `approval` events from the admin API; `stateful` flag in tool registration. |
| W04 effects | Done in C01 for currency. Still open: the statement export must carry each entry's `idempotency_key` (the outbox key, not the bank's internal `:authorize`/`:capture` keys) and `refund_of`. |
| W09 receipt | Emit the new receipt fields, the record-key clean/repaired partition, `op` in `state/versions.jsonl`, checkpoint `gateway_id`, the twin block, and `@2` in `bundle.json`. |
| W10 verifier | Implement revision 2 from the contracts: closure rules and X11 to X18, version table, epochs, sections 6 and 7.1 to 7.4, `--witness-pubkey`, the new codes. The current verifier fails X11 to X18. |
| W12 twins | Produce `twin/twin_manifest.json` and `twin_state.jsonl`, `compare_fields` per table, and `self_disagreement` from fault-free replicate pairs. |
| W19 hold windows | Size H per class from covering latencies with the order-statistic rule (`tools.md` section 6.2). |
| W05 evaluators | Done in C01. Keep `finance_invariant_definitions()` equal to the fixture. |
| W11 harness | `rb-check` prints the soundness line; scorer uses `bundle.md` section 7.3 for LLM twins. |
| W13, W20 baselines | Use `RepairContext.redo`; B3 and B5 rerun from each task's first event. |
| W01 ledger | Accept the `approval` kind and new fields; the event fixture head is now `3b180144…`. |
| W21 console | Show `approval_event` from the live gateway; never a browser clock. |

## Revision 2.1 — orchestrator, 28 Nov 2026

Two clarifications found by W06, no change to rules R1 to R5.

- D00-56: views must not contain forward references (a read or predicate result naming a version
  written later). `rb-verify` must reject such a bundle with `E_FORWARD_REF`; the closure engine
  keeps its fixed-point loop. **Acts:** W10c (verifier).
- D00-57: a read's `versions` map to `record_keys` through the version table, never by position.
  **Acts:** W08 (redo footprint), and W02 (the store must write reads that satisfy it).
