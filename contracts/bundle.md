# contracts/bundle.md — the export bundle and the `rb-verify` contract

Owner: Agnibha (bundle layout and verifier CLI). Producer: W09 (receipt and bundle export).
Consumer: W10 (`rb-verify`), W11 (`rb-check`), the console's verify button, and the judges.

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
  state/invariants.json        invariant definitions, evaluable from state/versions.jsonl
  bank/statement.json          the mock bank's own statement, exported from the bank container
  witness/checkpoints.jsonl    signed head-hash checkpoints from the witness host
  twin/                        optional: twin_manifest.json and twin_state.jsonl (check 8)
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
    "events": "contracts/events.schema.json@1",
    "receipt": "contracts/receipt.schema.json@1",
    "closure": "contracts/closure_spec.md@1"
  }
}
```

Every file in the bundle except `bundle.json` itself appears in `files` with its SHA-256. A verifier
checks those digests first; a mismatch is `E_FILE_DIGEST` and nothing else is reported, because the
bundle is not trustworthy.

## 3. `state/versions.jsonl`

One line per record version in the run, ascending by `seq_no`:

```json
{ "version_id": "version:v_bank1", "record_key": "vendor_bank_account:VBA1",
  "table": "vendor_bank_account", "seq_no": 1, "value_hash": "…", "value": { },
  "prev_version_id": "version:v_bank0", "writer_event_seq": 1,
  "status": "reverted", "rederived_from": null, "epoch": 0 }
```

- `status` is one of `live`, `superseded`, `fenced`, `reverted`, `rederived`.
- `value` is the full record value, so invariants can be re-evaluated. `value_hash` is the SHA-256 of
  the JCS encoding of `value`; a verifier recomputes it.
- Deletes appear as a version with `"value": null` and `"op": "delete"` on their writing event.

## 4. Merkle leaf files

`state/clean_before.jsonl`, `state/clean_after.jsonl` and `state/repaired_after.jsonl` each hold the
leaves of one Merkle tree, in the sorted order the tree uses:

```json
{ "record_key": "invoice:INV7", "version_id": "version:v_match_pre", "value_hash": "…" }
```

The leaf and node rules are in the description of `receipt.schema.json`: leaf = SHA-256(0x00 ‖
record_key ‖ 0x1F ‖ version_id ‖ 0x1F ‖ value_hash), sorted by `record_key` then `version_id`,
internal node = SHA-256(0x01 ‖ left ‖ right) over 32-byte digests, odd node promoted unchanged,
empty tree root = 64 zeros. The clean set is every live version whose reference is **not** in the
damage set; the repaired set is every live version of a record key that **is** in the damage set.

A verifier recomputes the three roots from these files and compares them with the receipt. It also
checks that `clean_before` and `clean_after` list the same `(record_key, version_id, value_hash)`
triples — that is what "repair did not touch clean work" means operationally.

## 5. `bank/statement.json`

Exported from the bank container's own log, not from the gateway. This is the independent witness
for money.

```json
{ "schema_version": 1,
  "account": "rippleback-demo-operating",
  "exported_at": "2026-11-27T09:05:00Z",
  "entries": [
    { "bank_ref": "bk_10021", "idempotency_key": "t_pay1:0:1", "kind": "payout",
      "amount_minor": 420000, "currency": "INR", "state": "settled",
      "created_at": "2026-11-27T09:01:06Z", "refund_of": null },
    { "bank_ref": "bk_10044", "idempotency_key": "rb-repair:inc_0007:1:t_pay1", "kind": "refund",
      "amount_minor": 420000, "currency": "INR", "state": "settled",
      "created_at": "2026-11-27T09:03:40Z", "refund_of": "bk_10021" }
  ] }
```

## 6. `witness/checkpoints.jsonl`

```json
{ "checkpoint_id": "cp_0191", "gateway_id": "rb-gw-finale-1", "seq": 15000,
  "head_hash": "…", "observed_at": "2026-11-27T09:04:00Z",
  "witness_public_key": "…", "signature": "…" }
```

The signature is Ed25519 over the JCS encoding of the object without `signature`.

## 7. The eight checks

| # | Check | Inputs | Failure code |
|---|---|---|---|
| 1 | The hash chain is intact from `log_range.from_seq` to the head, `seq` is contiguous, and every witness checkpoint's `head_hash` equals the recomputed head at its `seq`. | `events.jsonl`, `witness/checkpoints.jsonl`, `receipt.chain` | `E_CHAIN_BROKEN`, `E_SEQ_GAP`, `E_WITNESS_MISMATCH` |
| 2 | The receipt signature verifies under `pubkey.ed25519.b64` and the key given on the command line, over the JCS encoding of the receipt without `signature`. | `receipt.json`, `pubkey.ed25519.b64`, `--pubkey` | `E_SIGNATURE_INVALID`, `E_PUBKEY_MISMATCH` |
| 3 | Recomputing the closure from `receipt.roots` over the events in `log_range`, using `contracts/closure_spec.md`, gives exactly `receipt.damage_set.members` — the same references, the same rule and edge attribution, and the same `damage_set_hash`. | `events.jsonl`, `receipt.roots` | `E_DAMAGE_SET_MISMATCH` (report `missing` and `extra` reference lists) |
| 4 | The `clean_before` and `clean_after` leaf sets are identical and both recompute to `receipt.clean_set_merkle.root_before` and `root_after`; neither contains a reference in the damage set. | `state/clean_*.jsonl`, `receipt.clean_set_merkle` | `E_CLEAN_SET_CHANGED`, `E_MERKLE_MISMATCH`, `E_CLEAN_SET_CONTAMINATED` |
| 5 | Every member of the damage set is accounted for exactly once, and the `counts` block agrees with the arrays (section 7.1). | `receipt.*` | `E_MEMBER_UNACCOUNTED`, `E_MEMBER_DOUBLE_CLAIMED`, `E_COUNT_MISMATCH` |
| 6 | Every receipt effect with an `external_ref` appears in the bank statement with the same amount, currency and idempotency key; every compensation has a matching statement entry whose `refund_of` points at the original; the statement holds no payout with an idempotency key that the log never submitted. | `receipt.effects`, `bank/statement.json`, `events.jsonl` | `E_BANK_MISMATCH`, `E_BANK_EXTRA_ENTRY`, `E_COMPENSATION_MISSING` |
| 7 | Every invariant in `state/invariants.json` evaluates to `pass` on the post-repair state built from `state/versions.jsonl`, and agrees with `receipt.invariants`. | `state/*`, `receipt.invariants` | `E_INVARIANT_FAILED`, `E_INVARIANT_DISAGREES` |
| 8 | Optional. The repaired state matches the twin: byte-identical record values for scripted agents, or within the declared tolerance for LLM agents. Skipped when `twin/` is absent, and reported as `skipped`, never as `pass`. | `twin/`, `state/versions.jsonl` | `E_TWIN_MISMATCH` |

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
| `open_items` | number of `open_items` |
| `clean_versions_untouched` | `clean_set_merkle.leaf_count` |

### 7.2 Invariant definitions

`state/invariants.json` is a list of declarative invariants so that a verifier never runs Rippleback
code:

```json
{ "schema_version": 1, "invariants": [
  { "id": "INV_PAYEE_MATCHES_APPROVAL",
    "description": "A payment's payee account equals the vendor bank account version that existed at approval.",
    "kind": "join_equality",
    "left": { "table": "payment", "field": "payee_account_id" },
    "right": { "table": "approval", "field": "payee_account_id_at_approval" },
    "join": [["payment.invoice_key", "approval.invoice_key"]] },
  { "id": "INV_LEDGER_BALANCES", "description": "Ledger debits equal credits.",
    "kind": "sum_equality",
    "left": { "table": "ledger_entry", "field": "debit_minor" },
    "right": { "table": "ledger_entry", "field": "credit_minor" } } ] }
```

Supported `kind` values are `join_equality`, `sum_equality`, `uniqueness`, `bound` and
`existence`; each carries the fields its name implies. Adding a kind is a contract change.

## 8. CLI

```
rb-verify BUNDLE.zip --pubkey KEY [--witness URL] [--bank-statement FILE]
                     [--twin] [--json REPORT.json] [--strict-warnings]
```

- `--pubkey` takes a base64 raw Ed25519 key or a path to a file containing one. Required: a verifier
  must not trust the key inside the bundle, it must compare the two.
- `--witness URL` fetches checkpoints from the witness host instead of trusting
  `witness/checkpoints.jsonl`. Without it, the bundled checkpoints are used and the report says so.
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

With `--manifest` it also scores against ground truth (`contracts/manifest.schema.json`): repair
recall, healthy retention, over-taint, irreversible leakage. Without it, it reports only what the
bundle can prove by itself.
