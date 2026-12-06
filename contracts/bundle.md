# contracts/bundle.md — the export bundle and the `rb-verify` contract

Owner: Agnibha (bundle layout and verifier CLI). Frozen; revision 2 (C01, see
`contracts/CHANGELOG.md`). Producer: W09 (receipt and bundle export). Consumer: W10 (`rb-verify`),
W11 (`rb-check`), the console's verify button, and the judges.

`rb-verify` is written from `contracts/` only. It must not import `rippleback`, read its source, or
need a running gateway. Everything in this file is therefore stated without reference to Rippleback
internals: file names, encodings and rules, nothing else.

---

## 1. What the bundle is

One zip file per incident, produced by the gateway and handed to anyone. It contains the log, the
state needed to re-check it, the receipt, the signature, the bank's own statement and the witness
checkpoints. It contains **no credentials, no private keys and no agent prompts** — only the hashes
of prompts.

```
bundle.zip
  bundle.json                  bundle metadata (section 2)
  receipt.json                 the receipt, validates against contracts/receipt.schema.json
  pubkey.ed25519.b64           base64 of the 32-byte raw Ed25519 public key that signed the receipt
  events.jsonl                 one sealed event per line, ascending seq, no gaps (events.schema.json)
  payloads/<sha256>.json       out-of-line payloads referenced by events[].payload_ref
  state/versions.jsonl         every version of every record in the run (section 3)
  state/clean_before.jsonl     clean-set Merkle leaves as of the fence (section 4)
  state/clean_after.jsonl      clean-set Merkle leaves after repair
  state/repaired_after.jsonl   repaired-set Merkle leaves after repair
  state/invariants.json        invariant definitions (section 7.2, contracts/invariants.schema.json)
  bank/statement.json          the mock bank's own statement, exported from the bank container
  witness/checkpoints.jsonl    signed head-hash checkpoints from the witness host (section 6)
  twin/                        optional: twin_manifest.json and twin_state.jsonl (section 7.3)
```

Line-delimited files are UTF-8, one JSON object per line, no trailing comma, ascending by their key
field. Hashes are lowercase hex SHA-256. Canonical JSON means RFC 8785 (JCS).

## 2. `bundle.json`

```json
{
  "schema_version": 1,
  "bundle_id": "bnd_2026_11_27_0007",
  "incident_id": "inc_0007",
  "run_id": "run_0042",
  "gateway_id": "rb-gw-finale-1",
  "mode": "docker",
  "created_at": "2026-11-27T09:05:00Z",
  "log_range": { "from_seq": 1, "to_seq": 15004 },
  "files": [
    { "path": "events.jsonl", "sha256": "…", "lines": 15004 },
    { "path": "receipt.json", "sha256": "…" }
  ],
  "contracts": {
    "events": "contracts/events.schema.json@2",
    "receipt": "contracts/receipt.schema.json@2",
    "closure": "contracts/closure_spec.md@2"
  }
}
```

Every file in the bundle except `bundle.json` itself appears in `files` with its SHA-256. A verifier
checks those digests first; a mismatch is `E_FILE_DIGEST` and nothing else is reported, because the
bundle is not trustworthy.

`contracts` names the contract revisions the bundle was produced against. `rb-verify` implements
revision 2 (`contracts/CHANGELOG.md`) and adds a warning when a bundle names another revision.

## 3. `state/versions.jsonl`

One line per record version in the run, ascending by `seq_no`:

```json
{ "version_id": "version:v_bank1", "record_key": "vendor_bank_account:VBA1",
  "table": "vendor_bank_account", "op": "update", "seq_no": 1, "value_hash": "…", "value": { },
  "prev_version_id": "version:v_bank0", "writer_event_seq": 1,
  "status": "reverted", "rederived_from": null, "epoch": 0 }
```

- `seq_no` is the version's position in the store's version order, increasing through the file.
- `op` is the write operation that produced the version: `create`, `update` or `delete`. A delete
  is a tombstone: its `value` is null.
- `status` is one of `live`, `superseded`, `fenced`, `reverted`, `rederived`.
- `value` is the full record value, so invariants can be re-evaluated. `value_hash` is the SHA-256 of
  the JCS encoding of `value`; a verifier recomputes it.
- `writer_event_seq` is the `seq` of the `write` event that produced the version, and null for state
  seeded before the run. `epoch` is that event's epoch (0 for seeded state).
- The file is also the closure's **version table** (`closure_spec.md` section 2): a version whose
  `writer_event_seq` is null or below `log_range.from_seq` was written before the view, and the
  closure takes its `record_key`, `table` and `op` from this line. Every version that a root or a
  damage-set member names appears here.

## 4. Merkle leaf files

`state/clean_before.jsonl`, `state/clean_after.jsonl` and `state/repaired_after.jsonl` each hold the
leaves of one Merkle tree, in the sorted order the tree uses:

```json
{ "record_key": "invoice:INV7", "version_id": "version:v_match_pre", "value_hash": "…" }
```

The leaf and node rules are in the description of `receipt.schema.json`: leaf = SHA-256(0x00 ‖
record_key ‖ 0x1F ‖ version_id ‖ 0x1F ‖ value_hash), sorted by `record_key` then `version_id`,
internal node = SHA-256(0x01 ‖ left ‖ right) over 32-byte digests, odd node promoted unchanged,
empty tree root = 64 zeros.

The sets are defined by record key (decision D00-53). A record key is **damaged** when one of its
versions is in the damage set, and **repair-created** when its first version was written in a
repair epoch (`epoch` 1 and above in `state/versions.jsonl`), for example a record a redone task
created after rule R5 found an omission. The **clean set** is the live version of every record key
that is neither damaged nor repair-created; the **repaired set** is the live version of every
damaged or repair-created record key. A deleted record's live version is its tombstone.

**Concurrent keys (decision D00-62).** A repair runs while clean lanes keep working, so a clean
record key can gain a version after the fence was installed. Such a key is **concurrent**: it is
neither damaged nor repair-created, and at least one of its versions has a `writer_event_seq`
greater than the `cutoff_seq` of the incident's install `fence` event (every such version is in
epoch 0: a key with a version written in a repair epoch is repair-created, whether or not its first
version was, because a redone task can update a record the original task died before writing). Its live version
at the fence and at the end of the repair differ by design, so a concurrent key is left out of
`clean_before`, `clean_after` and both clean roots, and the receipt lists it in
`clean_set_merkle.concurrent_keys` (sorted; absent or empty when there is none). Every other clean
key is in both files, and its live version is the same in both. A verifier derives the concurrent
keys from `state/versions.jsonl` and the install event in `events.jsonl`; the listed keys must equal
the derived ones, and the keys of the clean files must be exactly the record keys of
`state/versions.jsonl` that are neither damaged, repair-created nor concurrent
(`E_CLEAN_SET_CHANGED` otherwise). So a clean record cannot be left out unless a clean lane wrote
it after the fence, and a record the repair wrote cannot pass as one a clean lane wrote.

A verifier recomputes the three roots from these files and compares them with the receipt. It also
checks that `clean_before` and `clean_after` list the same `(record_key, version_id, value_hash)`
triples — that is what "repair did not touch clean work" means operationally.

## 5. `bank/statement.json`

Exported from the bank container's own log, not from the gateway. This is the independent witness
for money. Each entry maps one line of the bank's `GET /statement` export (`tools.md` section 6.1):
`bank_ref` is the bank's `entry_id`, `kind` is `payout`, `refund`, `transfer` or `transfer_reversal`,
`idempotency_key` is the key the outbox sent for that effect, and `refund_of` is the `bank_ref` that
a refund or a transfer reversal compensates (null otherwise).

```json
{ "schema_version": 1,
  "account": "rippleback-demo-operating",
  "exported_at": "2026-11-27T09:05:00Z",
  "entries": [
    { "bank_ref": "bk_10021", "idempotency_key": "t_pay1:0:1", "kind": "payout",
      "amount_minor": 420000, "currency": "INR", "state": "settled",
      "created_at": "2026-11-27T09:01:06Z", "refund_of": null },
    { "bank_ref": "bk_10044", "idempotency_key": "rb-comp:inc_0007:1:e_pay1", "kind": "refund",
      "amount_minor": 420000, "currency": "INR", "state": "settled",
      "created_at": "2026-11-27T09:03:40Z", "refund_of": "bk_10021" }
  ] }
```

A view that starts after seq 1 (decision D00-74) leaves out the entries the bank made before the view's first event.

Repair keys follow `tools.md` section 6 (decision D00-47): the k-th effect a redone task submits in
repair epoch e carries `rb-repair:<incident_id>:<e>:<original task id>:<k>`, and a compensation of
an original effect carries `rb-comp:<incident_id>:<e>:<effect id>` (ids without their `task:` or
`effect:` prefix).

## 6. `witness/checkpoints.jsonl`

```json
{ "checkpoint_id": "cp_0191", "gateway_id": "rb-gw-finale-1", "seq": 15000,
  "head_hash": "…", "observed_at": "2026-11-27T09:04:00Z",
  "witness_public_key": "…", "signature": "…" }
```

The signature is Ed25519 over the JCS encoding of the object without `signature`. Each entry of
`receipt.witness_checkpoints` is exactly one of these objects, `gateway_id` included, and every
`gateway_id` equals the bundle's and the receipt's.

**Trusted root (decision D00-50).** The witness runs on a different cloud account from the gateway
and generates its Ed25519 key there; the private key never leaves the witness host and the gateway
never holds it. The public key is published out of band before the run, in the submission's
deployment notes and at the witness host's `/pubkey` URL, and a verifier pins it with
`--witness-pubkey`. `rb-verify` trusts a checkpoint only when its `witness_public_key` equals the
pinned key and its signature verifies under that key; it never trusts the copy of the key inside the
bundle or the receipt, for the same reason as the receipt key (D00-15). A witness key equal to the
receipt signing key is rejected, because a gateway that signs its own checkpoints witnesses nothing.
Without `--witness-pubkey`, check 1 still matches every checkpoint's head hash and gateway id but
cannot verify signatures, and adds the warning "witness key not pinned"; with `--strict-warnings`
that warning fails the run.

### 6.1 Freshness (decision D00-72)
A signature does not expire. A receipt is true of the ledger as of `receipt.chain.head_seq`, so an old
signed receipt still verifies after the ledger has moved on. A caller who needs "current" supplies a
reference head and `rb-verify` compares the receipt with it. The comparison is reported in a separate
`freshness` object and is not a ninth check: the table of section 7 keeps eight checks. It runs only
when the caller asks for it.
- `--current-head SEQ:HASH`: the head the caller read from the live ledger, or from a witness, just
  now. `SEQ` is a positive integer and `HASH` is 64 lowercase hex characters.
- `--fresh-from-witness`: the reference is the checkpoint with the highest `seq` among those the
  `--witness URL` host serves for this bundle's `gateway_id`, **before** the log-range filter of
  section 8, counting only checkpoints whose signature verifies under `--witness-pubkey`. It needs both
  options.
- `--max-lag N` (default 0): how many events the reference may be ahead of the receipt's head.
Exactly one of `--current-head` and `--fresh-from-witness` may be given. `--max-lag` without one of
them, or both sources together, is a usage error (exit code 3).
Let R be `receipt.chain.head_seq` and C the reference `seq`.
1. C greater than R: the lag is C - R. The receipt is **stale** (`E_RECEIPT_STALE`) when the lag is
   greater than N.
2. C equal to R: the reference hash must equal `receipt.chain.head_hash`, otherwise `E_RECEIPT_FORK`.
3. C less than R, with C at or above `log_range.from_seq`: the reference hash must equal the
   recomputed chain hash at C, otherwise `E_RECEIPT_FORK`. For `--current-head` this case is also
   `E_RECEIPT_AHEAD`: a head read now cannot be behind a receipt that is genuine. For a witness
   reference it passes with lag 0, because a checkpoint is older than the newest events.
4. C less than R and below `log_range.from_seq`: `E_RECEIPT_AHEAD` for `--current-head`; for a witness
   reference it passes with lag 0 and the detail says the hash could not be compared.
5. A malformed `--current-head`, a witness source with no pinned key, no checkpoint of this gateway
   whose signature verifies, or a chain that check 1 could not recompute: `E_FRESHNESS_UNVERIFIABLE`.
The object is `{ "requested": true, "source": "current_head" | "witness", "result": "pass" | "fail",
"receipt_head_seq": R, "reference_seq": C, "lag": n, "max_lag": N, "detail": "...", "code": "E_..." }`
(`code` only on failure). When nothing was asked, it is `{ "requested": false, "result": "skipped" }`.
A failed freshness result makes the verdict `fail` (exit code 1) even when the eight checks pass.
A nonce challenge is not part of this revision. A receipt is signed once, so a nonce could be echoed
beside it but not signed into it; a signed freshness statement would need a second signature from the
gateway. The head comparison needs none, and its reference can come from the independent witness.
## 7. The eight checks

| # | Check | Inputs | Failure code |
|---|---|---|---|
| 1 | The hash chain is intact from `log_range.from_seq` to the head, `seq` is contiguous, and every witness checkpoint's `head_hash` equals the recomputed head at its `seq` and its `gateway_id` equals the bundle's. With `--witness-pubkey`, every checkpoint's `witness_public_key` equals the pinned key, differs from the receipt signing key, and its signature verifies (section 6). | `events.jsonl`, `witness/checkpoints.jsonl`, `receipt.chain`, `receipt.witness_checkpoints`, `--witness-pubkey` | `E_CHAIN_BROKEN`, `E_SEQ_GAP`, `E_WITNESS_MISMATCH`, `E_WITNESS_KEY_MISMATCH`, `E_WITNESS_SIGNATURE_INVALID` |
| 2 | The receipt signature verifies under `pubkey.ed25519.b64` and the key given on the command line, over the JCS encoding of the receipt without `signature`. | `receipt.json`, `pubkey.ed25519.b64`, `--pubkey` | `E_SIGNATURE_INVALID`, `E_PUBKEY_MISMATCH` |
| 3 | Recomputing the closure from `receipt.roots` over the events in `log_range` whose epoch is below `receipt.repair_epoch`, with the version table of `state/versions.jsonl`, using `contracts/closure_spec.md` revision 2, gives exactly `receipt.damage_set.members` — the same references, the same rule and edge attribution, the same `fault_only` flags, and the same `damage_set_hash`; and `receipt.soundness` agrees with the roots and the log (section 7.4). | `events.jsonl`, `state/versions.jsonl`, `receipt.roots`, `receipt.soundness` | `E_DAMAGE_SET_MISMATCH` (report `missing` and `extra` reference lists), `E_ROOT_UNRESOLVED`, `E_SOUNDNESS_MISMATCH` |
| 4 | The `clean_before` and `clean_after` leaf sets are identical and both recompute to `receipt.clean_set_merkle.root_before` and `root_after`; no clean leaf's version or record key belongs to the damage set, and no clean leaf is of a repair-created key (section 4). | `state/clean_*.jsonl`, `state/versions.jsonl`, `receipt.clean_set_merkle` | `E_CLEAN_SET_CHANGED`, `E_MERKLE_MISMATCH`, `E_CLEAN_SET_CONTAMINATED` |
| 5 | Every member of the damage set is accounted for exactly once, the `counts` block agrees with the arrays, every redone task starts at its first tainted input, and every effect's covering point agrees with the log (section 7.1). | `receipt.*`, `events.jsonl` | `E_MEMBER_UNACCOUNTED`, `E_MEMBER_DOUBLE_CLAIMED`, `E_COUNT_MISMATCH`, `E_REDO_POSITION`, `E_COVERING_MISMATCH`, `E_IMPLICIT_TASK`, `E_EXTERNAL_DEPENDENT` |
| 6 | Every receipt effect with an `external_ref` appears in the bank statement with the same amount, currency and idempotency key; every compensation has a matching statement entry whose `refund_of` points at the original and whose idempotency key is `rb-comp:<incident_id>:<repair_epoch>:<effect id>`; the statement holds no payout or transfer with an idempotency key that the log never submitted; no two `effect_submit` events share an idempotency key; and every `effect_submit` of a redo task carries `rb-repair:<incident_id>:<repair_epoch>:<original task id>:<k>`, with k = 1, 2, … in the order that redo task submitted them (the redo task and its original are named by the `repair_step` `redo_task` event). | `receipt.effects`, `bank/statement.json`, `events.jsonl` | `E_BANK_MISMATCH`, `E_BANK_EXTRA_ENTRY`, `E_COMPENSATION_MISSING`, `E_IDEMPOTENCY_KEY` |
| 7 | Every invariant in `state/invariants.json` evaluates to `pass` on the post-repair state built from `state/versions.jsonl` (section 7.2), and agrees with `receipt.invariants`. | `state/*`, `receipt.invariants` | `E_INVARIANT_FAILED`, `E_INVARIANT_DISAGREES` |
| 8 | Optional. The post-repair state matches the twin under section 7.3: every compared record identical for scripted or deterministic agents; for LLM agents, clean and restored records identical and rederived records within the stated tolerance. Skipped when `--twin` is not given, `twin/` is absent, or an LLM twin did not replay the clean tasks' recorded responses; reported as `skipped`, never as `pass`. | `twin/`, `state/*`, `receipt.restored_versions`, `receipt.twin` | `E_TWIN_MISMATCH` |

### 7.1 Accounting rules for check 5

A damage-set member is accounted for by exactly one of these:

- a `version:` member — the entry in `restored_versions` whose `tainted_version` is that reference;
- an `effect:` member — the entry in `effects` whose `ref` is that reference;
- a `task:` member — the entry in `tasks` whose `ref` is that reference;
- any member — an entry in `open_items` whose `ref` is that reference, which is the only allowed
  escape and must carry a `why` and a `proposed_action`.

A member named by two of them is `E_MEMBER_DOUBLE_CLAIMED`; a member named by none is
`E_MEMBER_UNACCOUNTED`. The `counts` block must satisfy, exactly:

| field | equals |
|---|---|
| `damage_set` | number of `damage_set.members` |
| `restored` | entries of `restored_versions` with `mode` in {`restore`, `tombstone`} |
| `rederived` | entries of `restored_versions` with `mode` = `rederive` |
| `effects_cancelled` | entries of `effects` with `action` = `cancelled` |
| `effects_compensated` | entries of `effects` with `action` = `compensated` |
| `tasks_redone` | entries of `tasks` with `disposition` = `redone` |
| `tasks_cancelled` | entries of `tasks` with `disposition` = `cancelled` |
| `tasks_not_redone` | entries of `tasks` with `disposition` = `not_redone`; the field may be absent when that number is 0 |
| `open_items` | number of `open_items` |
| `clean_versions_untouched` | `clean_set_merkle.leaf_count` |

Two more rules, both recomputed from `events.jsonl`:

- **Redo position** (`E_REDO_POSITION`). A task with `disposition: "redone"` has `as_of_seq` equal
  to its first tainted input: the `via.event_seq` of its damage-set member, or for a task root the
  `seq` of its first event in `log_range`. The log holds a `repair_step` with `step: "redo_task"`,
  `target` the task, `from_seq` equal to `as_of_seq` and `redo_task` equal to the entry's
  `redo_task`. A cancelled task has `as_of_seq: null` and is fault-only.
- **Implicit tasks** (`E_IMPLICIT_TASK`, `tools.md` section 1.1). A task whose `task_start` in
  `events.jsonl` has `payload.mode: "implicit"` is never redone and never cancelled by repair: when
  it is in the damage set, its `tasks` entry has `disposition: "not_redone"`, `redo_task: null`,
  `as_of_seq: null` and a non-empty `note`, and the log has no `repair_step` with `step:
  "redo_task"` for it. Any other disposition for an implicit task is `E_IMPLICIT_TASK`.
  A task that is not implicit may also be `not_redone` (D00-73), when the redo path could not
  re-run it (an orchestrator or assistant task, a task of a kind the redo does not know, a redo
  that was not served or ended as an error). Its `tasks` entry then has `disposition:
  "not_redone"`, `redo_task: null`, `as_of_seq: null` and a `note` that starts with `not redone: `
  and states the reason after it, and the log has no `repair_step` with `step: "redo_task"` for it.
  A `not_redone` entry without that note, with a redo, or whose task the log redoes, is
  `E_IMPLICIT_TASK`. The repair still finishes: restores, cancels, compensations and the other
  redos are done, and the task is the owner's to re-run.
- **Tasks that depend on an external task** (`E_EXTERNAL_DEPENDENT`). A task that read a tainted version
  written by an implicit task (or by another task of this kind) finds that version restored or
  tombstoned and not written again, so repair does not redo it and does not stop. Its entry is in
  `open_items`, not in `tasks`: `ref` is the task, `why` is exactly
  `depends on the output of an external task the owner must re-run`, and `approval` is `not_required`. For every `open_items` entry with that `why`: its
  `ref` must be a task member of the damage set, the log has no `repair_step` with `step: "redo_task"`  for it,
  `tasks` has no entry for it, `approval` is `not_required`, and `events.jsonl` has a `task_start`  with
  `payload.mode: "implicit"`. Anything else is `E_EXTERNAL_DEPENDENT`.
- **Covering point** (`E_COVERING_MISMATCH`). An effect's `covered_at` is the first `fence` event
  with `operation` `install` or `extend` whose `members_added` contains the effect, and its
  `covering_latency_seconds` is that event's `ts` minus the `ts` of the effect's `effect_submit`.

### 7.2 Invariant definitions

`state/invariants.json` validates against `contracts/invariants.schema.json` (decisions D00-17 and
D00-51). It is a list of declarative invariants so that a verifier never runs Rippleback code.
`contracts/fixtures/invariants/invariants_finance.json` holds the five finance invariants the G1
workload exports, and `invariant_vectors.json` next to it gives states with the result every
evaluator must return.

**State.** Invariants are evaluated on the post-repair state built from `state/versions.jsonl`. For
each `record_key`, take its version with the greatest `seq_no` among those whose `status` is `live`
or `rederived`. If that version's `value` is null (a tombstone) the record has no row; otherwise its
`value` object is one row of the version's `table`.

**Values.** A field reads as the row's top-level member of that name, and as null when the row has
no such member. Two values are equal when they are the same JSON value, numbers compared by numeric
value. An integer is a number with no fractional part: `100.0` is the integer 100, while `100.5`,
the string `"100"` and booleans are not integers.

**Kinds.** Every definition has an `id` (unique in the file), a `description` and a `kind`. A
column is `{ "table": <table>, "field": <field> }`. A join is a non-empty list of pairs
`["<left table>.<field>", "<right table>.<field>"]`; a left row and a right row match when every
pair's two fields are equal.

| kind | fields | passes when |
|---|---|---|
| `join_equality` | `left`, `right` (columns), `join` | for every matching pair of a `left.table` row and a `right.table` row, `left.field` equals `right.field`. A left row with no matching right row is not checked; use `existence` for that. |
| `sum_equality` | `left`, `right` (columns) | the sum of `left.field` over every row of `left.table` equals the sum of `right.field` over every row of `right.table`. A missing field adds 0; any other value that is not an integer fails the invariant. |
| `uniqueness` | `table`, `fields` (non-empty list of field names) | no two rows of `table` have equal values in every one of `fields`. A missing field reads as null and nulls are equal, so two rows that both lack the fields are duplicates. |
| `bound` | `left`, `right` (columns), `operator` (`<`, `<=`, `>`, `>=`, `==`), `join` | for every matching pair, `left.field operator right.field` holds. The four order operators need both values to be numbers, else the invariant fails; `==` is the equality above. A left row with no matching right row is not checked. |
| `existence` | `source`, `required` (columns) | every row of `source.table` has a `source.field` value equal to the `required.field` value of some row of `required.table`. |

`uniqueness` and `existence` compare scalars: a compared value that is an object or an array fails
the invariant. An empty table passes every kind, and both sums of an empty `sum_equality` are 0. An
evaluator reports `pass` or `fail` only; it fails an invariant of an unknown kind. Adding a kind is
a contract change.

```json
{ "schema_version": 1, "invariants": [
  { "id": "INV_PAYEE_MATCHES_APPROVAL",
    "description": "A payment payee equals the account recorded at approval.",
    "kind": "join_equality",
    "left": { "table": "payment", "field": "payee_account_id" },
    "right": { "table": "approval", "field": "payee_account_id_at_approval" },
    "join": [["payment.invoice_key", "approval.invoice_key"]] },
  { "id": "INV_LEDGER_BALANCES", "description": "Ledger debits equal ledger credits.",
    "kind": "sum_equality",
    "left": { "table": "ledger_entry", "field": "debit_minor" },
    "right": { "table": "ledger_entry", "field": "credit_minor" } },
  { "id": "INV_INVOICE_NUMBER_UNIQUE", "description": "Every invoice number appears once.",
    "kind": "uniqueness", "table": "invoice", "fields": ["invoice_number"] },
  { "id": "INV_PAYMENT_NOT_OVER_PO", "description": "A payment does not exceed its purchase order.",
    "kind": "bound",
    "left": { "table": "payment", "field": "amount_minor" }, "operator": "<=",
    "right": { "table": "purchase_order", "field": "total_minor" },
    "join": [["payment.invoice_key", "purchase_order.invoice_key"]] },
  { "id": "INV_PAYMENT_HAS_APPROVAL",
    "description": "Every payment has an approval for the same invoice.",
    "kind": "existence",
    "source": { "table": "payment", "field": "invoice_key" },
    "required": { "table": "approval", "field": "invoice_key" } } ] }
```

### 7.3 The twin comparison (check 8)

Check 8 compares the post-repair state with the final state of the twin: the paired fault-free run
of the same workload and seed with the fault removed (generator G3, W12). The criterion comes from
Theorem 2 of `paper/theory/theory.tex` (decision D00-52).

**Files.** `twin/twin_manifest.json`:

```json
{ "schema_version": 1, "twin_run_id": "run_0042_twin", "seed": 20261127,
  "comparison": "distributional", "llm_replay_cache": true,
  "compare_fields": {
    "payment": ["invoice_key", "payee_account_id", "amount_minor", "currency"],
    "ledger_entry": ["payment_key", "debit_minor", "credit_minor"] },
  "self_disagreement": 0.01, "self_disagreement_pairs": 40 }
```

`twin/twin_state.jsonl` has one line per record present at the end of the twin run, ascending by
`record_key`: `{ "record_key", "table", "value_hash", "value" }`, with `value_hash` the SHA-256 of
the JCS encoding of `value`. Deleted records are left out.

**What is compared.** The post-repair state is the row model of section 7.2. Every record key
present in either state is compared, in one of four classes:

- **clean**: the record key of a `clean_after` leaf;
- **restored**: the record key of a `restored_versions` entry with mode `restore` or `tombstone`;
- **rederived**: the record key of an entry with mode `rederive`, or a repair-created key
  (section 4);
- **twin_only**: a key present only in the twin and in none of the classes above.

A key agrees when it is present in both states with equal hashes, and differs otherwise.

**Exact comparison** (`comparison: "exact"`). Used when every agent is scripted or deterministic,
or replays the recorded responses of every task. By Theorem 2(b) the post-repair state then equals
the fault-free run on every record, so every compared key is compared on its whole `value_hash` and
the tolerance is zero: one differing key fails check 8 with `E_TWIN_MISMATCH`.

**Distributional comparison** (`comparison: "distributional"`, LLM agents, Theorem 2(c)):

1. It needs `llm_replay_cache: true`: the twin replays the recorded model responses of every task
   outside the damage set, so clean tasks see the same noise in both runs. Otherwise check 8 is
   `skipped` with that reason, because no valid comparison exists.
2. Clean and restored keys are compared on their whole `value_hash`, with tolerance zero. A clean
   record must agree by Theorem 2(a) and Theorem 1 (an object outside the damage set does not
   differ in the clean counterfactual), and a restore is deterministic. A difference here is a
   soundness or repair failure and fails check 8.
3. Rederived and twin_only keys are compared on their projection onto `compare_fields[table]`: the
   object holding exactly those fields, a missing one as null, hashed as the SHA-256 of its JCS
   encoding. A table with no `compare_fields` entry is compared on its whole value. Let n be the
   number of these keys and D the number that differ. By Theorem 2(c), a rederived record is drawn
   from the twin's own distribution given the clean tasks' noise, so it differs from the twin with
   the probability that two fault-free draws differ from each other. `self_disagreement` p is
   W12's upper bound on that probability, measured from `self_disagreement_pairs` pairs of
   fault-free replicates of the scenario. Then E[D] ≤ n·p, and Markov's inequality gives
   P(D > t) ≤ α, whatever the dependence between records, for

   **t = max(0, ⌈n·p / α⌉ − 1), with α = 0.05.**

   Compute t exactly on the decimal value of p written in the manifest (rational arithmetic, not
   binary floating point). Check 8 passes when D ≤ t and fails with `E_TWIN_MISMATCH` when D > t.
   With p = 0 the tolerance is zero, which is the exact comparison. When t ≥ n no outcome could
   fail, so the result is `warn` ("tolerance admits every rederived key"), never `pass`. A
   distributional manifest without `self_disagreement` fails with `E_TWIN_MISMATCH`.

The receipt's `twin` block states the comparison, the differing keys with their class, and for a
distributional comparison n, D, p, α and t; the verifier recomputes all of them, and any
disagreement is `E_TWIN_MISMATCH`. This per-bundle test bounds the false-alarm rate of one
comparison at α; the paper's faithfulness claim (experiment E2) pools incidents and is W12's
analysis, not this check's.

### 7.4 The soundness claim (check 3)

`receipt.soundness` must agree with the receipt and the log:

- `r5_added_roots` is exactly the set of roots with `named_by: "repair_extension"`, `r5_fired` is
  true exactly when that set is non-empty, every such root is the `target` of a `repair_step` with
  `step: "extend"` in `log_range`, and `r5_rounds` is the largest `round` of those events (0 when
  there are none);
- `class` is `unclaimed` exactly when some `unmediated_channels` entry has `observed: true`, and
  `commission` otherwise.

An external application behind an implicit credential has channels the gateway cannot see. For
every agent that has a `task_start` with `payload.mode: "implicit"` in `events.jsonl`, the
receipt's `unmediated_channels` must hold two entries with `component` equal to the agent id and
`observed: true`: channel `external_app.model_calls` (assumption `A1`: the application's own calls
to a model provider) and channel `external_app.internal_state` (assumption `A2`: state the
application keeps between its own steps). Their presence makes the class `unclaimed` by the rule
above. A missing entry is `E_SOUNDNESS_MISMATCH`.

A disagreement is `E_SOUNDNESS_MISMATCH`. The report and the human table state the claim as the
receipt does: "sound over the commission-fault class" and whether R5 fired, or "no soundness claim"
for `unclaimed`. `rb-verify` never reports unconditional soundness (`closure_spec.md` section 1).

## 8. CLI

```
rb-verify BUNDLE.zip --pubkey KEY [--witness URL] [--witness-pubkey KEY]
                     [--bank-statement FILE] [--twin] [--json REPORT.json] [--strict-warnings]
                     [--current-head SEQ:HASH | --fresh-from-witness] [--max-lag N]
```

- `--pubkey` takes a base64 raw Ed25519 key or a path to a file containing one. Required: a verifier
  must not trust the key inside the bundle, it must compare the two.
- `--witness URL` fetches checkpoints from the witness host instead of trusting
  `witness/checkpoints.jsonl`. Without it, the bundled checkpoints are used and the report says so.
  The URL answers with JSON lines, one section 6 object per line. A host serves every checkpoint it
  has signed, so `rb-verify` keeps those whose `gateway_id` is the bundle's and whose `seq` lies in
  the bundle's `log_range`, and ignores the rest. Check 1 then fails with `E_WITNESS_MISMATCH` when
  none are left, or when the host lacks a checkpoint that `receipt.witness_checkpoints` cites. A
  host that answers with nothing is a failure, not a downgrade to the bundled file. A host that
  cannot be reached is exit code `2`.
- `--witness-pubkey` takes the witness's base64 raw Ed25519 key, or a path to a file containing one,
  pinned out of band (section 6). Without it, checkpoint signatures are not verified and the report
  warns.
- `--current-head`, `--fresh-from-witness` and `--max-lag N` ask for the freshness comparison of section 6.1.
- `--bank-statement FILE` uses an externally supplied statement instead of `bank/statement.json`.
- `--twin` runs check 8; without it check 8 is `skipped`.
- Exit codes: `0` all checks passed (warnings allowed unless `--strict-warnings`), `1` at least one
  check failed, `2` the bundle could not be read or a file digest did not match, `3` bad usage.

Output is a human-readable table on stdout and, with `--json`, this report:

```json
{ "schema_version": 1, "bundle_id": "bnd_2026_11_27_0007", "verdict": "fail",
  "verifier_version": "0.1.0", "checked_at": "2026-11-27T09:06:00Z",
  "checks": [
    { "id": 1, "name": "chain", "result": "pass", "detail": "15004 events, head matches 3 checkpoints" },
    { "id": 3, "name": "closure", "result": "fail", "code": "E_DAMAGE_SET_MISMATCH",
      "detail": "1 extra, 0 missing", "extra": ["version:v_led1"], "missing": [] },
    { "id": 8, "name": "twin", "result": "skipped", "detail": "no twin/ in bundle" } ],
  "warnings": ["no witness checkpoints in bundle"] }
```

The report also carries a top-level `freshness` object (section 6.1).
`verdict` is `pass`, `fail` or `unreadable`. Every check appears exactly once with result `pass`,
`fail`, `skipped` or `warn`.

## 9. The ten mutation tests

W10's acceptance is that an honest bundle passes and each of these fails with the stated code. The
harness produces the mutants from an honest bundle; the mutation names are fixed so the test report
can be read next to the plan.

| Mutation | Must fail with |
|---|---|
| delete one event from `events.jsonl` | `E_SEQ_GAP` or `E_CHAIN_BROKEN` |
| edit one value in `state/versions.jsonl` | `E_MERKLE_MISMATCH` (clean record) or `E_INVARIANT_FAILED` |
| reorder two events | `E_CHAIN_BROKEN` |
| overclaim a repaired record (`restored_versions` entry for a record never restored) | `E_MEMBER_DOUBLE_CLAIMED` or `E_MERKLE_MISMATCH` |
| omit an open item | `E_MEMBER_UNACCOUNTED` |
| change a clean record after repair | `E_CLEAN_SET_CHANGED` |
| shrink the damage set in the receipt | `E_DAMAGE_SET_MISMATCH` with a non-empty `missing` |
| forge the signature | `E_SIGNATURE_INVALID` |
| truncate the chain below the last checkpoint | `E_WITNESS_MISMATCH` |
| make the bank statement disagree | `E_BANK_MISMATCH` or `E_BANK_EXTRA_ENTRY` |
Two more mutants test section 6.1 (D00-72): an honest receipt checked against a reference head more than `--max-lag` events ahead fails with `E_RECEIPT_STALE`, and one checked against a reference with the same `seq` and a different hash fails with `E_RECEIPT_FORK`.

## 10. `rb-check`

`rb-check` (W11) is a separate, thinner command over the same bundle. It prints SEED's two checks
and the stopwatch, from the ledger only:

```
rb-check BUNDLE.zip [--manifest MANIFEST.json] [--json OUT.json]
```

- Check A, "every change was put right": every damage-set member is restored, re-derived, cancelled,
  compensated or listed as an open item with an approved action, and the clean-set roots match.
- Check B, "unrelated work untouched": `clean_before` and `clean_after` are identical.
- Stopwatch: identify, contain and repair seconds from `receipt.stopwatch`.
- The soundness line of section 7.4, copied from `receipt.soundness`.

With `--manifest` it also scores against ground truth (`contracts/manifest.schema.json`): repair
recall, healthy retention, over-taint, irreversible leakage. Without it, it reports only what the
bundle can prove by itself.
