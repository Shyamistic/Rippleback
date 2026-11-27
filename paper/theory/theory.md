# Rippleback theory — readable companion

This is the plain-language companion to `theory.tex`. The `.tex` file is the
authoritative version: it carries the full statements and complete proofs and is
meant to drop into the paper as the model section plus proof appendix. This file
says the same things in prose, and puts the honest corrections first, because the
closure engine (W06) and the independent verifier (W10) are being built from the
same contract this document checks.

The split Rippleback relies on: **detection is heuristic, repair given a root is
a theorem.** Everything here takes the root set `X` as given (assumption A3, root
coverage, is stated, never proved). The results are statements about what the
gateway log alone lets you prove about damage and repair.

---

## 1. What is wrong in the plan or the frozen contract, and the fix

These are the items where the plan (sections 1.4–1.5) or
`contracts/closure_spec.md`, `contracts/tools.md`, `contracts/DECISIONS.md` state
something too strongly or leave a hole. Each has a counterexample, a corrected
statement, and the contract edit. Ordered by severity. Full detail is in
`theory.tex` section 10; the labels (F1…) are used in my report.

**F1 — Soundness is false against "any behaviour"; restrict to commission faults
and extend at repair time (headline).**
`closure_spec.md` §1 and plan Theorem 1(a) say the damage set is sound for *any*
agent behaviour consistent with the log. It is not. Counterexample (an
**omission**): a poisoned document makes the inbox agent *not* create a payment
that the clean run would create; a reconciler then looks up that payment, gets
`RB_NOT_FOUND`, and writes "nothing pending". Nothing the reconciler read is in
the damage set (the payment has no version at all in the real run), so a log-only
closure leaves the reconciler and its report out — yet the report differs in the
counterfactual. A backward reading of the log cannot see an output the fault
*prevented*. **Fix:** state soundness over the *commission-fault class* (new
assumption A10, "footprint determinacy": untainted tasks read the same object
identities and see the same keys present in both worlds), and recover the general
case with a new rule **R5** (repair-time extension): when redo produces an object
or reads a key that was absent in the real run, add it to `X`, re-close, re-fence,
iterate to a fixed point. This is Retro-style selective re-execution discovering
new dependencies. It matches the limitation already noted in research report 02
§4.2(4) and plan §1.7 — here it is a theorem (`theory.tex` Proposition 2) with a
named escape, not a footnote. *Edit:* add A10 and R5 to `closure_spec.md` §1, §3,
§5; W10 must not assert soundness beyond the commission class and should flag
incidents where redo triggered R5.

**F2 — R4(b) is unsound for tainted creates and deletes.**
R4(b) and worked example X6 exempt a predicate over immutable fields (and any key
lookup) from the phantom rule. Counterexample: a tainted **create** of an invoice
with immutable `vendor_id = V9` (clean would be V3). A report query
`vendor_id = 'V3'` excludes the tainted row (R4(a) misses it) and the field is
immutable (current R4(b) misses it), yet the report differs. Same for a tainted
tombstone (delete). The exemption silently assumes the immutable field's value is
the same in both worlds, which holds for an *update* but not for a *create* or
*delete* (a membership change). **Fix:** R4(b) also fires, whatever the
predicate's fields, when the tainted version is a create or a delete. X6
(update-only) stays valid; add vectors **X11** (tainted create + immutable-field
query) and **X12** (tainted delete) to `closure_examples.json`.

**F3 — The fence must key on the producing task's input-taint, over every input
kind, with the cutoff at the lock-read install position.**
Plan §3.6 fences only "reads of tainted versions". That misses tainted message
claims and deliveries, poisoned document reads, `tool_result` taint through
`derived_from`, **phantom predicate reads** (R4 — there is *no* tainted object in
the result set to block), and `task_start` under a tainted config (X9). It also
leaves a race: a closure computed over a stale prefix and installed later misses
events in between. **Fix:** the fence evaluates the `input_tainted` predicate of
`closure_spec.md` §4 under the commit lock and **holds the outputs** of any task
that has a tainted input; the closure cutoff is the install position read under
the lock (`theory.tex` Definition 7, Theorem 4). This is the single-commit-point
analogue of Airlock's fence-then-prune.

**F4 — Redo is a suffix replay from the first tainted input, not whole-task
re-execution.**
Plan §1.5/§3.8 "redo the tainted tasks with fresh noise" re-runs a partially
tainted task's *clean prefix* too, duplicating or diverging outputs that were not
in the damage set — a second payout, for instance. **Fix:** replay the clean
prefix verbatim and recompute only from the first tainted input. This is the
splicing result of execution-state unlearning (arXiv:2609.04875): the prefix is
mathematically shared between the two worlds, so it is reused for free (`theory.tex`
Lemmas 4–5, Definition 9.4).

**F5 — Redo order is event-level (`seq`) topological, not whole-task.**
"Redo in log order" at task granularity can serialise a reader before the writer
it depends on when tainted tasks interleave reads and writes. **Fix:** process
tainted *events* in increasing `seq`; when a task's suffix reads an object
produced by another tainted task, that producer's event is earlier and already
redone (`theory.tex` Theorem 2(b)).

**F6 — Repair idempotency key must include a per-task effect ordinal.**
D00-20 / `tools.md` §6 derive the redo key from `(incident, epoch, task)`. A
redone task that submits two bank effects then issues two effects with the same
key; the bank deduplicates and silently drops the second payout. **Fix:** key is
`(incident, epoch, task, k)` for the `k`-th effect; the bank-statement check
(`bundle.md` check 6) must expect the ordinal.

**F7 — Proposition 2 needs content-oblivious claim order (A9′), not just A9.**
The `queue.claim` refinement (a sibling worker on the same queue stays clean) is
unsound if the queue hands out items by a content-dependent priority: a tainted
amount can change which item the sibling claims. A9 (replica symmetry) does not
forbid this. **Fix:** `tools.md` §4.7 fixes a content-oblivious claim order (e.g.
FIFO by enqueue position); add assumption A9′.

**F8 — Theorem 3's `D` is per-effect covering latency; the `E[N]·P(D>H)` form
needs an effect-stationary reading.**
Plan §1.5 ("to the fence") and report 02 §4.3 ("to identifying the root") define
`D` differently, and the factorisation assumes an independence that need not
hold. **Fix:** define `D_i` per effect as submission-until-first-covering-fence;
the exact release count is `Σ 1{D_i > H}`; the usable design rule is the
distribution-free sizing of `H` from the order statistic of calibration latencies
(`theory.tex` Theorem 3).

**F9 — Task-reference roots must propagate.**
R1 admits `task:T` as a root and the fence schema and D00-11 rely on task
references, but R2/R3 and the §5 algorithm never taint a root task's outputs, so a
task root taints nothing. **Fix:** treat a root task's `task_start` as a tainted
input at its first position (R5 first clause); add a vector with a `task:` root.

**F10 — "Fault-only" must mean "the spawn event is tainted", not "spawned from a
tainted message".**
The prose and the pseudocode in `closure_spec.md` can disagree: if a message is a
root but the spawning task is clean, the clean run would still spawn the child, so
cancelling it (fault-only) destroys legitimate work and breaks repair
faithfulness. **Fix:** fault-only iff the `spawn` event itself is tainted (the
pseudocode is right; fix the prose).

**F11 — A version inherits from its base, so base-version taint must propagate
even when the base read is not separately logged.**
`tools.md` §8 logs the base read "if one was fetched". When it is not, a new
version built on a tainted base escapes the closure. **Fix:** if a write's
`base_version` is in the damage set, its product version is too (a product-only
edge in R3). It is a no-op when the base read is logged and a soundness fix when
it is not.

**F12 — A single `seq`-ordered pass is sound; the stated reason for iterating is
wrong (result unchanged).**
D00-12 and `closure_spec.md` §5 say one pass is unsound because R4(b) can taint an
earlier query. But R4(b)'s witness version is required to be *earlier* than the
query, so every cause precedes its effect in `seq` order and one pass suffices
(`theory.tex` Lemma 2). Keep the fixed-point loop — incremental root addition
needs recomputation anyway — but change the justification from "single-pass
unsoundness" to "robustness to incremental roots and replay".

**F13 — The as-of rationale is overstated.**
Plan §1.5 argues every later writer of a record a redone task reads is tainted;
that is true only of writers that used the read version as their *base*. The
as-of read is still correct and conflict-free; only the justification needs the
base-writer qualification.

**F14 — Pruning must be ancestor-closed.**
Theorem 5's missed-damage loss is a clean monotone function of the threshold only
if the retained set is closed under closure *ancestors*, so no kept node reads a
pruned one during redo. Per-node pruning breaks the monotonicity that conformal
risk control needs. **Fix:** threshold the ancestor-corrected score (`theory.tex`
Definition 11, Lemma 6).

Two further points are limitations, not contract bugs, but must be stated wherever
soundness is claimed: error `tool_result`s (`RB_NOT_FOUND`, `RB_CONFLICT`) are
inputs an agent can branch on and are the mechanism of F1 (populate `derived_from`
on error results too); and a *stateful* third-party tool is hidden cross-task
state (an A2 breach) that the document-fallback does not capture, so such a tool
must be wrapped as a gateway record or declared, or soundness (not just precision)
is lost.

---

## 2. The model in one page

- **Log `L`**: a totally ordered sequence of events, the gateway the only writer,
  `seq` the single linearisation order.
- **Objects**: record versions, documents, messages, effects, tasks, configs,
  queue items, named by the `obj_ref` grammar. Each output event produces exactly
  one object.
- **Task `T`**: one unit of agent work with one context. Its inputs are its
  `read`, `predicate_read`, `msg_deliver`, `tool_result` and `task_start` events;
  its outputs are its `write`, `msg_send`, `effect_submit` and `spawn` events.
- **Black-box assumption (the whole modelling commitment)**: each output value is
  an unknown function `f_T` of the task's inputs delivered *before* that output,
  plus private noise `ω_T`. "Value" includes whether the output happens at all.
  An agent cannot move information between tasks except through the gateway
  (that is A1 + A2), and within a task an output depends only on earlier inputs
  (positionality).
- **Counterfactual run `L^{-X}`**: replay the same `f_T, ω_T` with each root
  replaced by its clean value. Repair's job is to make the real state match this
  run. An object "differs" if its value or its existence differs.
- **Assumptions A1–A9** are as in the plan, restated in the model's language.
  **A9′** (content-oblivious claim order) and **A10** (footprint determinacy) are
  added here because the proofs need them (F7, F1). A10 is the only assumption not
  enforced by the build; it is discharged by the repair-time extension R5.

The closure `C(X)` is the least set closed under R1 (roots) → R2 (forward through
a task from a tainted input, positional) → R3 (products, spawns, fault-only
tasks) → R4 (predicate reads, including the phantom case) → R5 (task roots and
repair-time extension). It is a least fixed point of a monotone operator, and a
single `seq`-ordered pass computes it (F12).

---

## 3. The theorems, in prose

**Theorem 1 — soundness and minimality (with Proposition of necessity).**
Under A1, A2, A4, A5, A6 and A10, every object that differs between the real run
and the clean counterfactual is in `C(X)`. The proof is an induction over `seq`:
a task that has read nothing tainted so far reads identical values in both worlds
(the phantom case is exactly what R4 covers), so its next output is identical.
*Minimality*: for every member there is a consistent agent behaviour under which
it really does differ — so no smaller set is safe against a black-box adversary.
This is the result that turns "taint everything after a tainted read" from a
heuristic into an optimality statement; it is the multi-agent, versioned,
predicate-and-spawn generalisation of the single-agent suffix-taint lower bound
in execution-state unlearning (arXiv:2609.04875). **Necessity of A10**: without
it, no function of the log and roots can be sound — the omission counterexample of
F1 has two consistent behaviours that the log cannot tell apart, one of which
changes a report the closure leaves out.

**Proposition 1 — predicate reads (R4).** R4 is exactly what keeps soundness true
when agents read through predicates on mutable fields or membership changes. Its
cost: once a table holds a tainted membership change (or a mutable-field change a
predicate tests), every later predicate read on that table is tainted, so
table-scanning workloads over-taint, monotonically in time. This is the quantity
the R4 ablation measures.

**Proposition 2 — the queue-claim refinement.** Under A9, A9′ and A10, a
`queue.claim` is tainted only if the one claimed item is tainted; a sibling worker
on the same queue stays clean. Modelling the claim as a predicate read over the
queue table would be sound but roughly double the over-taint (the Proposition 2
ablation, vector X7). A9 alone is not enough — see F7.

**Theorem 4 — no spread after the fence.** With fence install and every commit on
one lock, install the input-taint fence (F3) for the closure computed up to the
install position. Then no event after the fence commits a newly readable tainted
object and no tainted effect is released; the damage set grows only by held,
uncommitted items. This is the single-commit-point special case of Airlock's
Theorem 5 (arXiv:2611.06727), whose cross-site version needs fenced confirmation,
source-side labels, journal reconciliation and guarded release; our single gateway
collapses those into one lock. Enforcement must be at the commit point, not an
acknowledgement, because acknowledgement is not enforcement (arXiv:2610.15991
measured about half of calls still admitted after a revocation was acknowledged).

**Theorem 2 — counterfactual-faithful repair.** Restore tainted versions,
cancel/compensate/open-item the effects, cancel fault-only tasks, and **suffix-redo**
each remaining tainted task from its first tainted input (clean prefix replayed
verbatim), in event-`seq` order, reads served as-of each event's original position
with repairs overlaid, fresh context, fresh noise, fresh idempotency keys with a
per-effect ordinal. Then: (a) clean work is byte-identical and the untainted
Merkle root is unchanged; (b) with deterministic or replayed agents the state
equals the fault-free run exactly (Retro's criterion carried to agents); (c) in
general the redone region is distributed as the fault-free run conditioned on the
untainted noise, with released irreversible effects excluded as open items. As-of
reads are conflict-free because any later writer that used a read version as its
base is itself tainted and being redone, while an independent clean writer is kept
as a distinct version. Omission (F1) is handled by R5: the redone clean task now
produces the suppressed object, R5 adds it, and repair iterates to a fixed point
(terminating because the object universe is finite). Redo uses a fresh context
because polluted-context retry frequently fails (ESC-CR, arXiv:2609.26072).

**Theorem 3 — hold windows bound irreversible loss.** For an effect class with
hold window `H`, the number of tainted irreversible effects released equals
`Σ 1{D_i > H}` over per-effect covering latencies `D_i`; no repair can lower it,
because released effects are outside the system (the impossibility of full
satisfaction under conflicting irreversible actions, arXiv:2604.23283, is what
forces a bound rather than recovery). If per-incident latencies are exchangeable,
sizing `H` at the `⌈(1−α)(m+1)⌉`-th order statistic of calibration latencies keeps
the release probability at most `α` on a fresh incident — a falsifiable,
calibratable design rule. By Little's law (Little, 1961) the outbox holds about
`λH` effects at rate `λ`, with throughput unchanged.

**Theorem 5 — risk-controlled pruning (paper only).** Score each closure node by
predicted probability of being truly damaged, take the ancestor-corrected score
(max over the node and its closure descendants) so the retained set is
ancestor-closed, and choose the threshold by conformal risk control (Angelopoulos
et al., arXiv:2208.02814, Theorem 1). Then the expected missed-damage fraction on
an exchangeable fresh episode is at most `ε`. Exchangeability fails against an
adaptive attacker, so the guarantee is for non-adaptive families only and pruning
is never applied to payments or email. The ancestor-closed construction (F14) is
what makes the loss monotone in the threshold, which the conformal theorem
requires.

---

## 4. One property test per lemma

Each is a `hypothesis`-driven test that W06 (and, for log-only claims, W10) can
run against random footprint-class runs with the counterfactual twin as oracle.

| Result | Property to assert | Experiment |
|---|---|---|
| Lemma 1/2 (fixed point, one pass) | fixed-point closure = single-`seq`-pass closure, and both order-independent | — |
| Theorem 1 soundness | no object that differs between run and twin lies outside `C(X)` | E4 |
| Prop. of necessity | the omission run is missed statically, then caught by R5 | — |
| Theorem 1 minimality | every member differs under its witness behaviour; dropping any member is unsound | — |
| Proposition 1 (R4) | X5 phantom tainted, X6 update-only immutable query not; add X11/X12 for create/delete; tainted-query count non-decreasing | R4 ablation |
| Proposition 2 (queue) | X7 sibling stays out under A9′; a content-priority queue makes it come in | P2 ablation |
| Theorem 4 (fence) | no held-then-committed object becomes readable past a random install point; no tainted effect releases | W22 probes |
| Lemma 4 (prefix) | outputs before the first tainted input are byte-identical in run and twin | — |
| Lemma 5 / Thm 2(b) | deterministic replay repair equals the twin on every record; untainted Merkle root unchanged | E2 |
| Theorem 2(a) | every non-member record keeps its hash; no write–write conflict in as-of redo | E1 |
| Theorem 2 / R5 | repair terminates and reaches the twin on an omission-injecting generator | — |
| Theorem 3 | released count = `Σ 1{D_i > H}` on injected ground truth; order-statistic `H` holds release prob ≤ α on held-out incidents | E3 |
| Lemma 6 / Thm 5 | retained set ancestor-closed, loss non-increasing; empirical missed damage ≤ ε at the chosen threshold on exchangeable splits | E8 |

---

## 5. Novelty, in one line each

- **Minimal damage set (Thm 1):** Retro/Warp/Aire re-execute with application
  integration and deterministic replay and prove no minimality; we are gateway-only,
  black-box, non-deterministic, and prove the damage set is the smallest sound one.
  The one-task lower bound is execution-state unlearning (2609.04875), which we
  generalise and cite.
- **vs provenance repair (Airlock 2611.06727, MemTX 2607.23929, memory-rollback
  2608.10502, REVISE 2609.00643, DART 2605.23311, MRFR 2608.29228):** Airlock
  contains before commit and excludes adversaries; MemTX needs a memory protocol;
  memory-rollback is single-agent with no minimality and no external effects;
  REVISE is user revisions not faults; DART blocks unsafe local restores instead of
  repairing downstream; MRFR finds minimal replay sets inside the system. We repair
  committed, cross-agent, external-effect damage from the gateway with a black-box
  minimality statement.
- **Containment (Thm 4):** the single-commit-point case of Airlock's fence-then-prune;
  anchored at the commit lock because acknowledgement is not enforcement (2610.15991).
- **Faithful repair (Thm 2):** correctness defined against the counterfactual twin
  and tested statistically; suffix-redo with fresh context informed by ESC-CR
  (2609.26072); exact-under-determinism is Retro's criterion for agents.
- **Loss bound (Thm 3):** hold window sized from measured cross-agent detection
  latency with a calibration guarantee; the impossibility that forces it is
  Revisable-by-Design (2604.23283); occupancy by Little's law (1961).
- **Risk-controlled pruning (Thm 5):** a distribution-free missed-damage bound via
  conformal risk control (2208.02814; alternative Learn-then-Test 2110.01052),
  with the ancestor-closed construction that makes the monotone-loss hypothesis
  hold for agent repair.

All citations were opened at their primary source during preparation except the
three classic systems (Retro OSDI 2010, Warp SOSP 2011, Aire SOSP 2013), whose
existence and ideas were confirmed from the MIT undo-computing project page and
the ACM/MIT abstracts but whose internal performance numbers were not re-opened
and are not relied on here. No reference is invented.

---

## 6. What is not claimed

We do not detect faults (A3); soundness is conditional on root coverage and
complete mediation, and breaks (not merely loses precision) under a persistent
unmediated channel or a stateful third-party tool. We do not claim soundness
outside the commission-fault class without the repair-time extension. We do not
claim byte-identical redo for LLM agents — only clean records are byte-identical.
We do not claim to undo money that has left the system or email delivered, only to
bound and compensate it. We do not claim the pruning guarantee against adaptive
attackers. And we do not claim priority over provenance-based containment
(Airlock) or in-protocol cascading repair (MemTX); the contribution is the
gateway-only, black-box, post-commit, minimal, repaired and verifiable
combination.
