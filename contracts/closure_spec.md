# contracts/closure_spec.md — the damage set

Owner: Shyam. Frozen; revision 2.2 (C01 and V03, see `contracts/CHANGELOG.md`). This file is the whole
specification of the damage set. W06 (closure engine) implements it. W10 (`rb-verify`)
reimplements it independently from this file alone and must not read `rippleback/`. If the two
disagree, this file decides who is wrong. The proofs behind it are in `paper/theory/theory.tex`
(readable companion `theory.md`); where they differ from plan sections 1.4 and 1.5, the theory
documents win (decision D00-32).

Everything here is a pure function of the view defined in section 2. No clock, no network, no
database state, no model. Given the same view and the same roots, every implementation must return
the same set.

---

## 1. What the closure is for, and what it claims

Given a **root** set X — the objects a detector, an operator, a later audit or the repair-time
extension (rule R5) names as faulty — the closure C(X) is the set of everything in the run that the
roots could have influenced.

**Soundness, over the commission-fault class.** Theorem 1 (`theory.tex`) says C(X) contains every
object whose value or existence differs between the real run and the counterfactual clean run, for
every agent behaviour consistent with the log, under these assumptions:

| Id | Assumption | Enforced by |
|---|---|---|
| A1 | Complete mediation: every input and output of every task passes through the gateway and is logged. | network isolation, no agent credentials, bypass logging |
| A2 | Task-scoped state: no hidden state crosses tasks (memory only as a gateway tool; a stateful third-party tool is wrapped as gateway records, `tools.md` section 2). | fresh context per task, context-hygiene check |
| A4 | Log integrity: the gateway is the only writer; the log is append-only and hash-chained. | INSERT-only role, trigger, hash chain, witness |
| A5 | Mediated scheduling: which tasks run, and in what order, is decided by mediated events and fault-independent inputs. | queues and schedules are gateway primitives |
| A6 | Predicate reads are logged with their predicate fields, mutable fields and full result set. | the store fills `predicate_read` |
| A10 | Footprint determinacy: in the counterfactual run every task outside C(X) reads the same object identities and finds the same record keys present as in the real run. The fault changes values, not which objects exist, for untainted work. | not enforced; discharged at repair time by rule R5 |

A3 (root coverage) is stated, not proved: detection decides X and this file says nothing about
whether X is right. The `queue.claim` refinement additionally needs A9 (replica symmetry) and A9′
(content-oblivious claim order, `tools.md` section 4.7).

A10 is what restricts the claim to the **commission-fault class**: faults that change what tasks
wrote, sent, submitted or spawned. An **omission** — a fault that makes a task *not* create a record
the clean run would create, so that a later reader of the absent key is affected while reading
nothing tainted — leaves nothing in the log to taint, and no function of the log can be sound for
it (`theory.tex`, Proposition of necessity). Such cases are caught at repair time: rule R5 compares
each redone task's footprint with the original's and adds the tasks that observed a difference as
roots (section 5.1). The receipt records the class and whether R5 fired (`receipt.soundness`), and
no implementation or report may claim soundness beyond that class.

Two input channels are easy to miss and are part of the model. Error `tool_result`s (for example
`RB_NOT_FOUND`, `RB_CONFLICT`, `RB_FENCED`) are inputs an agent can branch on, so they carry
`derived_from` like any other result (`tools.md` section 3). A stateful third-party tool is hidden
cross-task state; unless it is wrapped as gateway records it breaks A2, and the receipt lists it in
`unmediated_channels`. Under a broken A1 or A2 the closure can be unsound, not merely imprecise.

**Minimality, at the granularity of the view.** For every member of C(X) there is an agent
behaviour consistent with the log, inside the commission class, under which that member differs
(Theorem 1, minimality). The closure reads object references, write operations, predicate *field
names* and the table's mutable fields; it never reads predicate constants or record values. So
C(X) is the smallest sound set among functions of that view. A closure that also parsed predicate
constants and compared record values could leave out a predicate read whose immutable-field
clauses exclude every tainted row (vector `X16`); this one deliberately does not (decision D00-41),
because the closure must stay value-free, deterministic and identical in two independent
implementations. That over-taint is part of what the R4 ablation measures. The view does hold write operations,
record keys and write positions, so a clean tombstone that removes a tainted row before a query
is visible to the closure, and revision 2.2 uses it (R4(b), "superseded before `q`"; vector
`X19`).

Soundness is why repair is complete; minimality is why healthy work survives.

## 2. Input: the view

The closure reads a **view**: the event bodies of one run that lie in `log_range`, in strictly
increasing `seq` order (`events.schema.json#/$defs/event_body`), plus a version table for versions
the events do not write.

**Epochs.** The closure for a repair in epoch e reads only events of epochs below e. The repair's
own events (its restores, tombstones, redone tasks, approvals) are neither inputs nor outputs of
that closure: they are verified by the Merkle, accounting, bank, invariant and twin checks, not by
membership. Earlier repairs (epochs 1 to e−1) are ordinary history and are read. The fence and the
repair planner use e = one more than the highest epoch in the log; `rb-verify` check 3 uses
`receipt.repair_epoch`. A test vector's log is already a view: every event in it is read.

**Version table.** Rule R4(b) needs, for a version in C, its table, its write operation and its
write position. A version written by a `write` event in the view takes them from that event. A
version written before the view — seeded state, or a write before `log_range.from_seq` — takes its
`record_key`, `table` and `op` from the bundle's `state/versions.jsonl` (`bundle.md` section 3) and
counts as written before every event of the view. Only roots can be such versions: every other
member is produced inside the view. A version root that is neither written in the view nor listed
in the version table is unresolvable; an implementation reports it as an error and does not guess
(`rb-verify` check 3 fails with `E_ROOT_UNRESOLVED`). Vector `X17` pins this.

The closure uses only these event kinds:

| Kind | Role |
|---|---|
| `task_start` | an input: gives a task its `config_version` and, when message-driven, its `parent_message` |
| `read` | an input: versions, documents, or one claimed queue item |
| `predicate_read` | an input: a `store.query` with its predicate fields, mutable fields and result set |
| `msg_deliver` | an input: a message became an input of a task |
| `tool_result` | an input: everything in `derived_from`, for `status` `ok` and `error` alike |
| `write` | an output: produces a version |
| `msg_send` | an output: produces a message |
| `effect_submit` | an output: produces an effect |
| `spawn` | an output: produces a task |

`tool_call`, `task_end`, `alert`, `fence`, `repair_step`, `approval`, `bypass_attempt`,
`effect_release`, `effect_compensate` and `config_change` are not inputs or outputs.
(`config_change` defines a `config:` object that can be a root; it is not itself an input of any
task.)

Object references use the `obj_ref` grammar of `events.schema.json`. These mappings matter:

- a `write` event produces `payload.version`, with `payload.op`, `payload.base_version` and, on a
  repair restore or tombstone, `payload.restored_from`;
- a `task_start` event for task `T` with `config_version` `c` means task `task:T` has the input
  `config:c` at that event's `seq`;
- a `spawn` event produces `payload.child_task`.

## 3. Rules

Let C be the damage set, a set of object references. `seq(e)` is the event's position. For a task
`T`, `inputs(T)` and `outputs(T)` are its input and output events as listed in section 2.

**R1 — roots.** X ⊆ C. A root may be any object reference: a record version, a document, a message,
an effect, a task or an agent configuration. A root keeps the attribution R1 with `via: null`.

**R2 — forward through a task.** If an input event `i ∈ inputs(T)` is *tainted* (section 4), then
every output event `o ∈ outputs(T)` with `seq(o) > seq(i)` is tainted, and the task `task:T` is in
C. Outputs of `T` logged *before* the first tainted input are **not** tainted by this rule: taint is
positional, because an output cannot depend on an input the agent had not yet received.

**R3 — products, fault-only tasks, and the base-version edge.**

- (a) If an output event is tainted, the object it produces is in C: a `write` puts its `version` in
  C, a `msg_send` its `message`, an `effect_submit` its `effect`, a `spawn` its `child_task`.
- (b) **Fault-only.** A task is fault-only exactly when a *tainted `spawn` event* produced it: its
  spawning task had a tainted input before the spawn, or is itself fault-only, or is a task root
  (R5(a)). Every output of a fault-only task is tainted, whatever it reads. A tainted
  `from_message` alone does **not** make the child fault-only: when the spawning task is clean, the
  clean run would still have spawned the child, so the child enters C through its own tainted input
  (usually its claim or delivery of that message) and is redone, not cancelled. Vector `X15` pins
  this.
- (c) **Base-version edge.** A version inherits what its writer did not set from its base. So if a
  `write` event has `base_version ∈ C`, the version it produces is in C, even when the writing task
  has no tainted input. The edge is product-only: it does not taint the writing task or its other
  outputs. It is a no-op when the writer logged a read of the base (R2 and R3(a) already apply) and
  a soundness fix when it did not (vector `X14`). Writes made during a repair (epoch 1 and above)
  are exempt, because they take nothing from their base: a repair **restore** copies the whole
  value of `restored_from` and is in C exactly when `restored_from ∈ C`; a repair tombstone
  (`restored_from: null`) and a redo task's write never enter C through this edge. Vector `X18`
  pins the exemption.

**R4 — predicate reads.** A `predicate_read` `q` on table `T_q` at position `p` is tainted if either

- (a) `result_versions(q) ∩ C ≠ ∅` — the result set contains a tainted version; or
- (b) there is a version `v ∈ C` of a record in table `T_q`, written at a position `< p` (or before
  the view), that is **not superseded before `q`** (below), such that **either** `v`'s write
  operation is a `create` or a `delete` (a membership change), **or**
  `predicate.fields(q) ∩ mutable_fields(q) ≠ ∅`.

Case (b) is the phantom case: a tainted version could have changed which rows the query returned,
so the query is tainted even when no tainted version appears in its result. A tainted update leaves
the record's immutable fields as they were, so a predicate that refers only to immutable fields
cannot see it (vector `X6`). A tainted create or delete changes membership itself — including the
immutable field values of a row that should not exist, or the absence of a row that should — so it
taints every later predicate read on the table, whatever the predicate's fields (vectors `X11`,
`X12`). A key lookup (`read` with `primitive: "key_lookup"`) is never tainted this way. Rule (b)
looks at field names only, never at predicate constants or record values, so a predicate that also
pins an immutable field to a value the tainted row cannot have is still tainted (vector `X16`,
section 1).

**Superseded before `q` (revision 2.2).** A version `v` is superseded before `q` when the view
holds a `write` event `s` with all of:

1. `s.op` is `delete` and `s.record_key` is the record key of `v`;
2. `s` lies at or after `v` and before `q`: `seq(v) ≤ seq(s) < p`, where a version written before
   the view counts as written before every event (so `s` may be the event that wrote `v`);
3. `s` is in epoch 0 (a tombstone written during a repair never supersedes: the bounded check does
   not cover repair history, and ignoring it can only keep a member);
4. `s` is **clean**: the `write` event `s` is not tainted (no tainted input of its task precedes
   it, and its task is neither fault-only nor a task root), and the version it produces is not a
   root (`∉ X`). The version may still be in C through the base-version edge R3(c).

A superseded `v` is not a phantom witness for `q`. The tombstone `s` happens in the clean run as
well as the real one, so from `seq(s)` on the row is gone in both runs, whatever `v` was, and `q`
cannot observe the difference; the only things that could differ for `q` are other tainted
versions, which rules (a) and (b) still consider. A tombstone that is tainted or is itself a root
does not discount, and neither does one of another key or one after the query (vectors `X12`,
`X20` and `X21`). Supersession reads only operation, record key and position, all in the view, so
the closure stays value-free.

The refined (b) is monotone in C. Growing C adds witnesses, and it can only turn a clean
tombstone tainted, which removes a discount. So the least fixed point of section 5 still exists,
and since `s` precedes `q`, the taint of `s` is settled before `q` is read.

Proposition 1 notes the cost: once a table holds a tainted membership change, or a tainted
mutable-field change, every later predicate read on that table that the rule covers is tainted, so
agents that scan shared tables over-taint. This is the main source of measured over-taint and the
subject of the R4 ablation.

**Proposition 2 refinement — `queue.claim`.** A `read` with `primitive: "queue_claim"` is tainted
only if `payload.claimed ∈ C`. It is not tainted because some other item in the queue is tainted,
and not by rule R4. This holds because the gateway evaluates the claim itself and, under assumption
A9 (replica symmetry: workers of one role are interchangeable and their outputs do not depend on
worker identity) and A9′ (the queue hands items out in an order that never depends on item content
or record values, `tools.md` section 4.7), which worker claimed which item is not a dependency.
A9 alone is not enough: a content-priority queue lets a tainted field change which item a sibling
claims. Without this refinement a queue-driven workflow taints every later claim on the same queue.

**R5 — task roots and the repair-time extension.**

- (a) **Task roots.** If `task:T ∈ X`, then `T`'s `task_start` is a tainted input at `T`'s first
  position, so every output of `T` is tainted (R2, R3). When the view holds no `task_start` for
  `T`, `T`'s first event in the view stands in for it. `task:T` keeps its R1 attribution and its
  products are attributed R3 via `task:T`. A task root is not fault-only unless a tainted spawn
  produced it. Without this clause a `task:` root would taint nothing (vector `X13`).
- (b) **Repair-time extension.** During repair, when a redone task's footprint differs from the
  original's, repair adds the tasks that observed the difference to X as task roots and recomputes
  C(X), until no footprint changes (section 5.1). This clause is executed by repair, not by
  `closure()`; `closure()` sees its result only as extra roots, each named with
  `named_by: "repair_extension"` in the receipt.

**Tainted tasks and fault-only tasks.** `task:T ∈ C` means "this task's work must be redone or
cancelled". Fault-only tasks (R3(b)) are cancelled by repair; every other task in C, including a
task root, is redone from its first tainted input (`strategy.md`). The distinction belongs to the
damage set, not to the repair plan, because `rb-verify` has to recompute it.

## 4. When an input is tainted

| Input event | Tainted when |
|---|---|
| `read`, `primitive: "key_lookup"` | any `versions[i] ∈ C` (a deleted key lists its tombstone version; a key that never existed lists none) |
| `read`, `primitive: "doc_get"` | any `documents[i] ∈ C` or any `versions[i] ∈ C` |
| `read`, `primitive: "memory_get"` | any `versions[i] ∈ C` |
| `read`, `primitive: "queue_claim"` | `claimed ∈ C` (Proposition 2) |
| `predicate_read` | rule R4 (a) or (b) |
| `msg_deliver` | `message ∈ C` |
| `tool_result`, `status` `ok` or `error` | any `derived_from[i] ∈ C` |
| `task_start` | `config:<config_version> ∈ C`, or `task:<task> ∈ X` (R5(a)) |

A tainted `task_start` taints every output of the task, since `seq(task_start) < seq(o)` for every
output `o` of that task. This is how a red-team prompt edit propagates (vector `X9`).

## 5. Algorithm

```
closure(roots, view):                        # view: events of epochs < e, plus the version table
    C = set(roots)
    members = {ref: Member(ref, R1, via=None) for ref in roots}
    require every version root to be written in the view or listed in the version table
    changed = True
    while changed:                           # monotone fixed point; order-independent result
        changed = False
        for e in view.events_in_seq_order():
            if e is an input event and not marked_tainted(e) and input_tainted(e, C):
                mark_tainted(e)              # input_tainted: section 4, with R4(b) as amended (2.2)
                rule = R4 if e.kind == "predicate_read" else R2
                add(C, task_ref(e.task_id), rule, via_from=cause_ref(e, C), via_seq=e.seq)
                changed = True
            if e is an output event and not marked_tainted(e):
                if task_is_root(e.task_id) or task_is_fault_only(e.task_id) \
                   or exists tainted input i of e.task with seq(i) < seq(e):
                    mark_tainted(e)
                    add(C, product_ref(e), R3, via_from=task_ref(e.task_id), via_seq=e.seq)
                    if e.kind == "spawn":
                        mark_fault_only(e.payload.child_task)      # R3(b): the spawn is tainted
                    changed = True
            if e.kind == "write":                                  # R3(c)
                if e.epoch == 0 and e.payload.base_version in C:
                    add(C, e.payload.version, R3, via_from=e.payload.base_version, via_seq=e.seq)
                elif e.epoch >= 1 and e.payload.restored_from in C:
                    add(C, e.payload.version, R3, via_from=e.payload.restored_from, via_seq=e.seq)
                (set changed = True when either add is new)
    return DamageSet(members)

superseded(v, q, C):                         # R4(b), revision 2.2
    for s in view.write_events():
        if s.op == "delete" and s.epoch == 0 and record_key(s) == record_key(v) \
           and seq_of(v) <= s.seq < q.seq \
           and not marked_tainted(s) and s.payload.version not in roots:
            return True
    return False
```

`add` keeps the attribution rule below when a reference is added twice. `task_is_root` is R5(a): a
root task's outputs are tainted as if its `task_start` were a tainted input.

The result is the least fixed point of a monotone operator and does not depend on iteration order.
A single forward pass in `seq` order already computes it, because every rule's cause precedes its
effect: an object is produced before it is read, R4(b) requires its witness to be written before
the query, a base or restore source exists before the write that uses it, and a task root's first
position precedes its outputs (`theory.tex` Lemma 2). The earlier claim that one pass is unsound
was wrong (decision D00-12 is superseded by D00-39). The loop is kept for robustness: roots are
added during an incident and by R5, and an implementation that recomputes from a partial state, or
replays events out of order, must still reach the same least fixed point. A correct one-pass
implementation and a correct fixed-point implementation return the same set.

**Attribution.** Each member carries the rule and the edge that put it there: `(ref, rule, via_from,
via_seq)`. A root is always R1 with `via: null`. When several rule applications would add the same
member, the attribution is the one with the smallest `via_seq`; ties break by rule order R1 < R2 <
R3 < R4 and then by `via_from` string order. So when the base-version edge and R3(a) both apply to
one write, R3(a) via the `task:` reference wins the `via_from` tie. No member is ever attributed to
R5: task roots are R1 and the extension adds R1 roots. Attribution is part of the contract because
the receipt and the console show it and `rb-verify` compares it.

**Incremental growth.** Adding a root later means recomputing `closure(X ∪ {x_new})`. The result is
a superset of the previous set (the rules are monotone in C), so repair extends and never retracts;
this is what makes repair idempotent and roots addable during an incident.

**Complexity.** With indexes on `(version_id)`, `(table, seq)` and `(task_id, seq)` each lookup is a
dictionary hit; a pass is O(events + refs). The W06 acceptance target is under 200 ms for a
15,000-event log.

### 5.1 The repair-time extension (rule R5(b))

Repair (W08) runs this loop; `closure()` stays a pure function.

1. Redo each tainted task from its first tainted input (`strategy.md`), in original event order.
2. Compare the redone suffix's **footprint** with the original suffix's: the set of record keys it
   wrote, and which of those writes were creates or deletes; the set of record keys its reads found
   present and found absent; the number of messages it sent to each agent; the number of effects
   of each kind it submitted; and the number of tasks of each role it spawned.
3. For each difference, find the tasks of the view, not already in C, that observed it at a
   position after the redone task's first tainted input `τ_T`:
   - a record key gained, lost, or found present or absent differently: every task with a `read`
     listing that key in `record_keys`, and every task with a `predicate_read` on its table;
   - a message gained or lost for agent `a`: every task that claimed from `a`'s queue;
   - a spawn gained or lost for role `r`: every task that claimed from a queue that role `r` claims
     from.
   An effect gained or lost has no in-run observer and adds nothing; it is planned like any other
   effect.
4. Add those tasks to X as task roots (`named_by: "repair_extension"`), log one `repair_step` with
   `step: "extend"` per added root and the round number, recompute C(X), extend the fence, plan
   the new members and continue at step 1 for them.
5. Stop when a round adds no root. The loop terminates because the run names finitely many objects
   and C only grows.

R5(b) roots taint every output of the observing task, including outputs it logged before the
observation. That is conservative, and acceptable because R5 only fires outside the commission
class, where no minimality is claimed. `receipt.soundness` records whether R5 fired, how many
rounds ran and which roots it added.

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

The examples below are the authoritative test vectors. They live in machine-readable form in
`contracts/fixtures/closure/closure_examples.json`, validated by
`contracts/closure_example.schema.json`, and W06, W10 and the harness all load that file rather than
hand-copying cases. Each example carries `roots`, a `log` of event bodies (the view), an optional
`versions` table for versions written before the view, `expected_closure` with the rule and edge
for every member, `expected_excluded` (objects that must stay out), and a note.

| id | What it pins down |
|---|---|
| `X1_chain` | the straight cascade: tainted vendor bank version → payment effect → payment record → ledger entry |
| `X2_diamond_and_ordering` | two consumers merging into one; and that a task's output logged *before* its tainted read stays clean (R2 is positional) |
| `X3_fanout_clean_lane` | an independent lane running at the same time stays entirely out of C (healthy-work retention) |
| `X4_message_hop_and_spawn` | document root → message → `queue.claim` delivery → spawn; the spawned task is fault-only because the spawn event is tainted |
| `X5_predicate_phantom` | R4 case (b): a tainted mutable field taints a query whose result set does not contain it |
| `X6_predicate_immutable_field` | R4 does not fire for a predicate over immutable fields when the tainted version is an update, and never for a key lookup |
| `X7_queue_claim_refinement` | Proposition 2: the worker that claimed the tainted message is tainted, the sibling worker on the same queue is not |
| `X8_delete_and_held_effect` | a tombstone write and a held irreversible effect are both in C; a reader of the tombstone is tainted |
| `X9_config_root` | a prompt edit as root taints every output of every task that ran under that configuration version |
| `X10_tool_result_derived` | a third-party `tool_result` carries taint through `derived_from` |
| `X11_predicate_tainted_create` | R4(b) fires for a tainted create even when the predicate refers only to immutable fields |
| `X12_predicate_tainted_delete` | R4(b) fires for a tainted delete even when the predicate refers only to immutable fields |
| `X13_task_root` | R5(a): a `task:` root taints every output of the task, including outputs logged before any read |
| `X14_base_version_edge` | R3(c): a write on a tainted base is in C although its writer logged no read; the writer and its other outputs stay out |
| `X15_message_root_clean_spawner` | R3(b): a child spawned by a clean task from a root message is redone, not fault-only |
| `X16_mixed_predicate_granularity` | R4(b) looks at field names only, so a mixed predicate that pins another row's immutable field is still tainted |
| `X17_preexisting_version_root` | a version root written before the view resolves its table from the version table and still drives R4(b) |
| `X18_repair_history` | in a later repair's view, an earlier restore or redo write on a tainted base stays out, and a restore from a tainted source comes in |
| `X19_clean_tombstone_supersedes` | R4(b), revision 2.2: a clean tombstone of the tainted row, before the query, takes the query out of C |
| `X20_tainted_tombstone_still_taints` | R4(b): a tombstone written after a tainted input is tainted, does not supersede, and the query stays in C |
| `X21_other_key_and_later_tombstone` | R4(b): a clean tombstone of another key, or one after the query, does not supersede |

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
Out: `version:v_match_pre`. This example is the reason R2 compares positions. `v_match1`'s base is
the root, so the base-version edge applies as well; R3(a) via `task:t_m1` wins the attribution tie.

### X3 `X3_fanout_clean_lane`

Two lanes run concurrently. Lane X reads the tainted vendor version and writes. Lane Y reads a
different vendor and writes. C contains lane X only. `task:t_y1` and `version:v_y1` must stay out;
an implementation that taints by agent, by role or by time window fails here.

### X4 `X4_message_hop_and_spawn`

Root is `document:d_poison`. The inbox task reads the document, sends `message:m1`; the orchestrator
claims `m1`, sends `message:m2` and spawns `task:t_pay2`; `t_pay2` claims `m2` and writes.
`task:t_pay2` is in C by R3 at the spawn (seq 6) and is marked **fault-only**, because the spawn
event itself is tainted (the orchestrator read the tainted `m1` first): the clean orchestrator would
not have spawned it, so repair cancels the task instead of redoing it. Attribution takes the spawn
(seq 6) over the later claim (seq 7) because the smaller `via_seq` wins.

### X5 `X5_predicate_phantom`

Root is a tainted invoice `status` version. The reporter runs
`store.query(invoice, status = 'approved' and period = '2026-11')`. The tainted version is **not** in
the result set — the fault moved that invoice out of the report. R4(b) still taints the query,
because `status` is a mutable field of `invoice` and a tainted version of an `invoice` row was
written earlier. The report version the reporter writes is therefore in C. Without R4, the false
report would be left in place: this example is the R4 ablation's expected failure.

### X6 `X6_predicate_immutable_field`

Same kind of root, a tainted *update*. A second reporter task queries `invoice` by `invoice_number`
only, an immutable field, and its result set holds no tainted version, so R4 fires on neither limb
and its write stays clean: an update cannot change an immutable field. A third task does a key
lookup of a clean version; also clean. C is just the root. This example stops an implementation
from treating "any query on a table with a tainted row" as tainted. It stays valid after revision
2 because the tainted version is an update; `X11` and `X12` are the create and delete cases.

### X7 `X7_queue_claim_refinement`

A compromised orchestrator sent two messages; only `message:m_bad` is a root. Worker `t_w1` claims
`m_bad`, worker `t_w2` claims `m_good` from the same queue. C contains `t_w1` and its write;
`t_w2`, its write and `message:m_good` stay out. This needs A9′: the queue hands out items in
enqueue order, never by content, so a tainted field cannot change which item `t_w2` claims. If
`queue.claim` were modelled as a predicate read over the queue table, R4(b) would taint `t_w2` as
well, and the measured over-taint of the whole finale run would roughly double. This example is
the Proposition 2 ablation.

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
back on the `doc_get` row of section 4. Error results carry `derived_from` too.

### X11 `X11_predicate_tainted_create`

Root is a tainted **create** of invoice INV60 whose immutable `vendor_id` is `V9` where the clean run
would have written `V3`. A reporter queries `invoice` by `vendor_id = 'V3'` only. The tainted row is
absent from the result, so R4(a) misses it, and the field is immutable; under revision 1 the report
escaped the closure although it differs in the clean run. R4(b) now fires because the tainted
version is a create. A key lookup of a clean invoice by another task stays clean.

### X12 `X12_predicate_tainted_delete`

Root is a tainted **delete** (tombstone) of invoice INV70. A reporter queries `invoice` by
`invoice_number = 'INV-0070'`, an immutable field, and gets nothing back because the row is
deleted. In the clean run the row exists and the report differs, so R4(b) fires for the tombstone.

### X13 `X13_task_root`

Root is `task:t_rogue`, a task an operator names as faulty. Its `task_start` is treated as a tainted
input (R5(a)), so its write logged right after the start, before any read, and its message are in
C, and the payments task that claims the message is tainted through the claim. A peer task that ran
under the same clean configuration stays out, and so does the configuration itself.

### X14 `X14_base_version_edge`

Root is invoice version `v_inv14_1`. A second task writes `v_inv14_2` with `base_version` equal to
the root, without a logged read of it, then writes an unrelated note. `v_inv14_2` inherits the
root's fields, so it is in C by the base-version edge (R3 via `version:v_inv14_1`); a reader of
`v_inv14_2` is tainted in turn. The writing task and its note stay out: the edge is product-only.

### X15 `X15_message_root_clean_spawner`

Root is `message:m15`, named directly. The orchestrator that sent it and spawned the payments task
to handle it read nothing tainted, so the spawn event is clean and the child is not fault-only. The
child enters C through its claim of `m15` (R2 with the Proposition 2 refinement) and is redone with
the clean message. The prose of revision 1 ("spawned from a tainted message") would have cancelled
work the clean orchestrator would still have spawned.

### X16 `X16_mixed_predicate_granularity`

Root is a tainted `status` update of invoice INV16. A reporter queries
`status = 'approved' AND invoice_number = 'INV-0042'`. INV16 can never satisfy the immutable clause,
so the report cannot depend on it, but R4(b) sees only that the predicate refers to the mutable
field `status` and taints the query. This over-taint is deliberate: the closure is minimal at the
granularity of its view, not at the level of predicate constants and record values (section 1,
decision D00-41).

### X17 `X17_preexisting_version_root`

Root is `version:v_inv2_pre`, an invoice version written before the view (seeded state). No event
writes or reads it, so its table, operation and position come from the example's `versions` table,
the stand-in for `state/versions.jsonl`. As an update written before every event, it taints a later
invoice query on the mutable field `status` through R4(b); a query on the `vendor` table stays
clean.

### X18 `X18_repair_history`

The view of a second repair (epoch 2) contains the first repair's events (epoch 1). The roots are
the first incident's root `v_a1` and a new root `v_b0`, a version written before the view. The
epoch-1 restore of VBA18 has the tainted `v_a1` as its base but copies the clean `v_a0`, so it stays
out, and so do the epoch-1 redo task and its write over the tainted payment version. The epoch-0
write `v_b1` built on the root `v_b0` comes in through the base-version edge, and the epoch-1
restore `v_b2`, which copied `v_b0`, comes in through its `restored_from`.

### X19 `X19_clean_tombstone_supersedes`

The minimal log of finding F1 (X12b, `paper/e4x/SUMMARY.md`), two events. Root is `version:v1`, a
record `K0` of table `B0` created before the view. Task `T0` deletes `K0` (tombstone `v2`, base
`v1`) and has read nothing. Task `T1` then runs a predicate read on `B0` and gets no rows. `v2` is
in C by the base-version edge. Under revision 2, R4(b) taints `T1`: `v1` is a create in C and `v2`
a delete in C. Under revision 2.2 `v1` is superseded by `v2`, a clean tombstone of `K0` between `v1`
and the query, and `v2` supersedes itself, so `T1` stays out and C is `{v1, v2}`. No agent behaviour
changes what `T1` reads: `T0`'s delete happens in both runs, so the row is gone in both.

### X20 `X20_tainted_tombstone_still_taints`

The same two tasks with a root that reaches the tombstone's writer. Root is `config:C0`. `T0`
starts under it, so its `task_start` is a tainted input, and it then deletes `K0` (tombstone `v2`,
base `v1`). `T1` runs the same predicate read. The delete is tainted: under another configuration
`T0` could have left the row alone, and then `T1` would have found it. `v2` is in C by R3(a), the
tombstone `s` is not clean, nothing supersedes, and R4(b) taints `T1`. C is `{C0, T0, v2, T1}`. The
exhaustive check agrees that `T1` has a witness behaviour. `v1` stays out.

### X21 `X21_other_key_and_later_tombstone`

Root is `version:v1`, the created record `K0`; the seeded record `K1` of the same table `B0` has
`version:v2`. (1) `T0` deletes `K1` (tombstone `v3`, clean). (2) `T1` runs a predicate read on `B0`
over an immutable field and gets no rows. (3) `T0` deletes `K0` (tombstone `v4`, base `v1`). The
tombstone `v3` is of another key and `v4` comes after the query, so `v1` is not superseded before
the query and `T1` is in C, as under revision 2. `v4` joins by the base-version edge. Supersession
needs the same key, a position at or after the tainted version, and a position before the query.
## 8. What the closure does not do

- It does not decide whether an object can be restored, compensated or only listed as open. That is
  `strategy.md` and the repair plan.
- It does not rank roots and does not detect anything.
- It does not know about hold windows or fences. The fence is installed *for* a damage set
  (`tools.md` section 10); growing the set extends it. It knows about epochs only to choose the
  view (section 2).
- It does not run the repair-time extension; repair does (section 5.1).
- It does not see unmediated channels or hidden state. If an agent received data the gateway did
  not deliver (A1), or kept state across tasks outside the gateway (A2), the closure can be unsound.
  The receipt lists observed unmediated channels and unwrapped stateful tools so a reader can judge
  that risk.
