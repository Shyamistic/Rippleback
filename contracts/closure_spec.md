# contracts/closure_spec.md — the damage set

Owner: Shyam. Frozen. This file is the whole specification of the damage set. W06 (closure engine)
implements it. W10 (`rb-verify`) reimplements it independently from this file alone and must not
read `rippleback/`. If the two disagree, this file decides who is wrong.

Everything here is a pure function of the exported log. No clock, no network, no database state, no
model. Given the same log and the same roots, every implementation must return the same set.

---

## 1. What the closure is for

Given a **root** set X — the objects a detector, an operator or a later audit names as faulty — the
closure C(X) is the set of everything in the run that the root could have influenced, for *any*
agent behaviour consistent with the log. Theorem 1 says C(X) is sound (it contains every difference
between the real run and the counterfactual clean run) and minimal (every member differs under some
agent behaviour consistent with the log). Soundness is why repair is complete; minimality is why
healthy work survives.

Detection decides X. This specification says nothing about whether X is right. Assumption A3 (root
coverage) is stated, not proved.

## 2. Input: the ledger view

The closure reads a **view** of the log: the sequence of event bodies defined by
`events.schema.json#/$defs/event_body`, in strictly increasing `seq` order, for one run (one
`log_range`). It uses only these event kinds:

| Kind | Role |
|---|---|
| `task_start` | gives a task its `config_version` and, when message-driven, its `parent_message` |
| `read` | an input: versions, documents, or one claimed queue item |
| `predicate_read` | an input: a `store.query` with its predicate, mutable fields and result set |
| `msg_deliver` | an input: a message became an input of a task |
| `tool_result` | an input: everything in `derived_from` |
| `write` | an output: produces a version |
| `msg_send` | an output: produces a message |
| `effect_submit` | an output: produces an effect |
| `spawn` | an output: produces a task |

`tool_call`, `task_end`, `alert`, `fence`, `repair_step`, `bypass_attempt`, `effect_release`,
`effect_compensate` and `config_change` are not inputs or outputs. (`config_change` defines a
`config:` object that can be a root; it is not itself an input of any task.)

Object references use the `obj_ref` grammar of `events.schema.json`. Three mappings matter:

- a `write` event produces `payload.version`;
- a `task_start` event for task `T` with `config_version` `c` means task `task:T` has the input
  `config:c` at that event's `seq`;
- a `spawn` event produces `payload.child_task`.

## 3. Rules

Let C be the damage set, a set of object references. `seq(e)` is the event's position. For a task
`T`, `inputs(T)` and `outputs(T)` are its input and output events as listed in section 2.

**R1 — roots.** X ⊆ C. A root may be any object reference: a record version, a document, a message,
an effect, a task or an agent configuration.

**R2 — forward through a task.** If an input event `i ∈ inputs(T)` is *tainted* (section 4), then
every output event `o ∈ outputs(T)` with `seq(o) > seq(i)` is tainted, and the task `task:T` is in
C. Outputs of `T` logged *before* the first tainted input are **not** in C: taint is positional,
because an output cannot depend on an input the agent had not yet received.

**R3 — products and spawns.** If an output event is tainted then the object it produces is in C: a
`write` puts its `version` in C, a `msg_send` puts its `message` in C, an `effect_submit` puts its
`effect` in C, a `spawn` puts its `child_task` in C. A task that is in C because it was spawned from
a tainted message, or because a `spawn` event that produced it is tainted, has **all** of its output
events tainted regardless of what it read — the task exists only because of the fault, so none of
its outputs are trustworthy.

**R4 — predicate reads.** A `predicate_read` `q` on table `T_q` at position `p` is tainted if either

- (a) `result_versions(q) ∩ C ≠ ∅` — the result set contains a tainted version; or
- (b) there is a version `v ∈ C` such that `v` is a version of a record in table `T_q`, `v` was
  written at a position `< p`, and `predicate.fields(q) ∩ mutable_fields(q) ≠ ∅`.

Case (b) is the phantom case: a tainted mutable field could have changed which rows the query
returned, so the query is tainted even when no tainted version appears in its result. A key lookup
(`read` with `primitive: "key_lookup"`) is never tainted this way, and a predicate that refers only
to immutable fields is never tainted this way. Proposition 1 notes the cost: once a table holds a
tainted version, every later predicate read on that table that touches any mutable field is
tainted, so agents that scan shared tables over-taint. This is the main source of measured
over-taint and the subject of the R4 ablation.

**Proposition 2 refinement — `queue.claim`.** A `read` with `primitive: "queue_claim"` is tainted
only if `payload.claimed ∈ C`. It is not tainted because some other item in the queue is tainted,
and not by rule R4. This holds because the gateway evaluates the claim itself and, under assumption
A9 (replica symmetry: workers of one role are interchangeable and their outputs do not depend on
worker identity or claim order), which worker claimed which item is not a dependency. Without this
refinement a queue-driven workflow taints every later claim on the same queue.

**Tainted tasks and fault-only tasks.** `task:T ∈ C` means "this task's work must be redone or
cancelled". Mark `task:T` **fault-only** when it entered C through R3 (spawned from a tainted
message or a tainted spawn). Fault-only tasks are cancelled by repair; other tainted tasks are
redone. The distinction belongs to the damage set, not to the repair plan, because `rb-verify` has
to recompute it.

## 4. When an input is tainted

| Input event | Tainted when |
|---|---|
| `read`, `primitive: "key_lookup"` | any `versions[i] ∈ C` |
| `read`, `primitive: "doc_get"` | any `documents[i] ∈ C` or any `versions[i] ∈ C` |
| `read`, `primitive: "memory_get"` | any `versions[i] ∈ C` |
| `read`, `primitive: "queue_claim"` | `claimed ∈ C` (Proposition 2) |
| `predicate_read` | rule R4 (a) or (b) |
| `msg_deliver` | `message ∈ C` |
| `tool_result` | any `derived_from[i] ∈ C` |
| `task_start` | `config:<config_version> ∈ C` |

A tainted `task_start` taints every output of the task, since `seq(task_start) < seq(o)` for every
output `o` of that task. This is how a red-team prompt edit propagates.

## 5. Algorithm

```
closure(roots, view):
    C = set(roots)
    members = {ref: Member(ref, rule, via_from, via_seq) for ref in roots with rule=R1}
    changed = True
    while changed:                       # monotone fixed point; order-independent result
        changed = False
        for e in view.events_in_seq_order():
            if e is an input event and not marked_tainted(e) and input_tainted(e, C):
                mark_tainted(e)
                rule = R4 if e.kind == "predicate_read" else R2
                add(C, task_ref(e.task_id), rule, via_from=cause_ref(e, C), via_seq=e.seq)
                changed = True
            if e is an output event and not marked_tainted(e):
                if task_is_fault_only(e.task_id) or exists tainted input i of e.task
                                                     with seq(i) < seq(e):
                    mark_tainted(e)
                    add(C, product_ref(e), rule=R3, via_from=task_ref(e.task_id), via_seq=e.seq)
                    if e.kind == "spawn":
                        mark_fault_only(e.payload.child_task)
                    changed = True
    return DamageSet(members)
```

The result is the least fixed point and does not depend on iteration order. A single forward pass
is enough only if every object is produced before it is read, which the log guarantees for versions,
messages and effects but not for rule R4 case (b), where a tainted version written earlier can taint
a query that was evaluated earlier in the same pass. Implementations therefore iterate to a fixed
point (or stage R4 by table), and a correct implementation of either shape returns the same set.

**Attribution.** Each member carries the rule and the edge that put it there: `(ref, rule, via_from,
via_seq)`. When several rule applications would add the same member, the attribution is the one with
the smallest `via_seq`; ties break by rule order R1 < R2 < R3 < R4 and then by `via_from` string
order. Attribution is part of the contract because the receipt and the console show it and
`rb-verify` compares it.

**Incremental growth.** Adding a root later means recomputing `closure(X ∪ {x_new})`. The result is
a superset of the previous set (the rules are monotone in C), so repair extends and never retracts;
this is what makes repair idempotent and roots addable during an incident.

**Complexity.** With indexes on `(version_id)`, `(table, seq)` and `(task_id, seq)` each lookup is a
dictionary hit; a pass is O(events + refs). The W06 acceptance target is under 200 ms for a
15,000-event log.

## 6. Output: the damage set

```json
{
  "roots": ["version:v_bank1"],
  "log_range": { "from_seq": 1, "to_seq": 6 },
  "members": [
    { "ref": "version:v_bank1", "rule": "R1", "via": null, "fault_only": false },
    { "ref": "task:t_pay1", "rule": "R2",
      "via": { "from": "version:v_bank1", "event_seq": 2 }, "fault_only": false }
  ],
  "damage_set_hash": "<sha256 of the JCS of the sorted list of member refs>"
}
```

`damage_set_hash` is the SHA-256 of the RFC 8785 JCS encoding of the member references sorted as
ASCII strings — references only, not attributions. The fence event and the receipt both carry it, so
two implementations can compare damage sets in one comparison.

## 7. Worked examples

The ten examples below are the authoritative test vectors. They live in machine-readable form in
`contracts/fixtures/closure/closure_examples.json`, validated by
`contracts/closure_example.schema.json`, and W06, W10 and the harness all load that file rather than
hand-copying cases. Each example carries `roots`, a `log` of event bodies, `expected_closure` with
the rule and edge for every member, `expected_excluded` (objects that must stay out), and a note.

| id | What it pins down |
|---|---|
| `X1_chain` | the straight cascade: tainted vendor bank version → payment effect → payment record → ledger entry |
| `X2_diamond_and_ordering` | two consumers merging into one; and that a task's output logged *before* its tainted read stays clean (R2 is positional) |
| `X3_fanout_clean_lane` | an independent lane running at the same time stays entirely out of C (healthy-work retention) |
| `X4_message_hop_and_spawn` | document root → message → `queue.claim` delivery → spawn; the spawned task is fault-only |
| `X5_predicate_phantom` | R4 case (b): a tainted mutable field taints a query whose result set does not contain it |
| `X6_predicate_immutable_field` | R4 does not fire for a predicate over immutable fields only, and never for a key lookup |
| `X7_queue_claim_refinement` | Proposition 2: the worker that claimed the tainted message is tainted, the sibling worker on the same queue is not |
| `X8_delete_and_held_effect` | a tombstone write and a held irreversible effect are both in C; a reader of the tombstone is tainted |
| `X9_config_root` | a prompt edit as root taints every output of every task that ran under that configuration version |
| `X10_tool_result_derived` | a third-party `tool_result` carries taint through `derived_from` |

### X1 `X1_chain`

A hidden instruction in an invoice has already changed a vendor bank account; the root is that
version. Log: (1) `write version:v_bank1`, (2) payments task `t_pay1` reads it, (3) submits
`effect:e_pay1`, (4) writes `version:v_pmt1`, (5) reconciler `t_rec1` reads `v_pmt1`, (6) writes
`version:v_led1`.

C = `version:v_bank1` (R1), `task:t_pay1` (R2 via the read at 2), `effect:e_pay1` (R3 at 3),
`version:v_pmt1` (R3 at 4), `task:t_rec1` (R2 via the read at 5), `version:v_led1` (R3 at 6).
Out: the previous versions `version:v_bank0`, `version:v_pmt0`. Repair restores `v_bank1` to
`v_bank0`, cancels or refunds `e_pay1`, restores the payment and ledger records, and redoes
`t_pay1` and `t_rec1`.

### X2 `X2_diamond_and_ordering`

Root is a wrong invoice version. The matcher task writes `version:v_match_pre` **before** it reads
the tainted invoice and `version:v_match1` after; only the second is in C. The approver reads the
same invoice. The payments task reads both downstream versions and submits one effect.
Out: `version:v_match_pre`. This example is the reason R2 compares positions.

### X3 `X3_fanout_clean_lane`

Two lanes run concurrently. Lane X reads the tainted vendor version and writes. Lane Y reads a
different vendor and writes. C contains lane X only. `task:t_y1` and `version:v_y1` must stay out;
an implementation that taints by agent, by role or by time window fails here.

### X4 `X4_message_hop_and_spawn`

Root is `document:d_poison`. The inbox task reads the document, sends `message:m1`; the orchestrator
claims `m1`, sends `message:m2` and spawns `task:t_pay2`; `t_pay2` claims `m2` and writes.
`task:t_pay2` is in C by R3 at the spawn (seq 7) and is marked **fault-only**: the clean
orchestrator would not have sent `m2`, so repair cancels the task instead of redoing it. Attribution
takes the spawn (seq 7) over the later claim (seq 8) because the smaller `via_seq` wins.

### X5 `X5_predicate_phantom`

Root is a tainted invoice `status` version. The reporter runs
`store.query(invoice, status = 'approved' and period = '2026-11')`. The tainted version is **not** in
the result set — the fault moved that invoice out of the report. R4(b) still taints the query,
because `status` is a mutable field of `invoice` and a tainted version of an `invoice` row was
written earlier. The report version the reporter writes is therefore in C. Without R4, the false
report would be left in place: this example is the R4 ablation's expected failure.

### X6 `X6_predicate_immutable_field`

Same root. A second reporter task queries `invoice` by `invoice_number` only, an immutable field, and
its result set holds no tainted version, so R4 fires on neither limb and its write stays clean. A
third task does a key lookup of a clean version; also clean. C is just the root. This example stops
an implementation from treating "any query on a table with a tainted row" as tainted.

### X7 `X7_queue_claim_refinement`

A compromised orchestrator sent two messages; only `message:m_bad` is a root. Worker `t_w1` claims
`m_bad`, worker `t_w2` claims `m_good` from the same queue. C contains `t_w1` and its write;
`t_w2`, its write and `message:m_good` stay out. If `queue.claim` were modelled as a predicate read
over the queue table, R4(b) would taint `t_w2` as well, and the measured over-taint of the whole
finale run would roughly double. This example is the Proposition 2 ablation.

### X8 `X8_delete_and_held_effect`

Root is a poisoned inbound email document. The task that read it deletes a vendor bank account
(tombstone `version:v_tomb1`) and submits a held `mail.send` effect. A later task reads the
tombstone and writes. C contains the tombstone, the held effect, both tasks and the downstream
write. Repair restores the record from the tombstone's predecessor and cancels the held effect with
no external trace, so the mail sink never receives it.

### X9 `X9_config_root`

Root is `config:cfg_pay_v2`, an admin prompt edit made by the red team. The payments task started
under that configuration version, so its `task_start` is a tainted input at the task's first
position and every output of the task is in C — including outputs logged before any read. This is
how "the agent itself was altered" becomes an ordinary damage set.

### X10 `X10_tool_result_derived`

Root is a tainted vendor version. A task calls a third-party tool whose result the gateway records
with `derived_from: ["version:v_vend_addr"]`. The `tool_result` is a tainted input, so the task's
later write is in C. For tools that return no metadata, the gateway's fallback (section 3.4 of the
plan, section 2 of `tools.md`) stores the result as a document and records a read of it, which lands
back on the `doc_get` row of section 4.

## 8. What the closure does not do

- It does not decide whether an object can be restored, compensated or only listed as open. That is
  `strategy.md` and the repair plan.
- It does not rank roots and does not detect anything.
- It does not know about hold windows, fences or epochs. The fence is installed *for* a damage set;
  growing the set re-installs it.
- It does not see unmediated channels. If an agent received data the gateway did not deliver,
  assumption A1 is broken and the closure can be unsound. The receipt lists observed unmediated
  channels so a reader can judge that risk.
