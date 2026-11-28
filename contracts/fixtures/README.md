# contracts/fixtures

Valid examples of every contract in this directory. Load them instead of hand-writing test data;
`tests/test_contracts.py` validates each one against its schema on every `make check`, so a fixture
that drifts from a contract fails the build.

| Path | Validates against | Used by |
|---|---|---|
| `closure/closure_examples.json` | `contracts/closure_example.schema.json` | W06 closure engine, W10 `rb-verify`, W11 harness |
| `events/incident_inc_0007.json` | `contracts/events.schema.json` (each array element) | W01 ledger, W06, W10 |
| `receipt/receipt_inc_0007.json` | `contracts/receipt.schema.json` | W09 receipt, W10 |
| `receipt/merkle_leaves.json` | no schema; the leaf-file shape of `bundle.md` section 4 | W09, W10 |
| `manifest/manifest_f05.json` | `contracts/manifest.schema.json` | W11 harness, W12 twins, scorer |
| `invariants/invariants_finance.json` | `contracts/invariants.schema.json`; equals W05's `finance_invariant_definitions()` | W05, W09, W10 |
| `invariants/invariant_vectors.json` | no schema; states and the result every invariant evaluator must return | W05, W10 |

## How the hashes in these files were produced

Nothing here is random. Every 64-hex value is `sha256(utf8("rippleback-fixture:" + label))`, where
the label is the name it stands for (`v_bank1`, `e_pay1`, and so on). That keeps the fixtures stable,
readable and regenerable, and it means no fixture value can be mistaken for a real payload digest.

The derived values were then computed with the rules in the contracts themselves:

- `events/incident_inc_0007.json` carries real chain fields: `payload_hash` is the SHA-256 of the
  JCS encoding of `payload`, and `hash` is the SHA-256 of the ASCII `prev_hash` followed by the JCS
  encoding of the event without `hash`, with the genesis `prev_hash` being 64 zeros (decisions
  D00-01 and D00-02). W01 must reproduce these exact values.
- `receipt/receipt_inc_0007.json` carries the real `damage_set_hash` for its member list, the real
  Merkle roots for the leaf sets in `merkle_leaves.json` (decision D00-14), and the real chain head
  of the event fixture.

Event 7's payload contains the float `1.0` on purpose. RFC 8785 encodes it as `1`, while
`json.dumps` keeps `1.0`, so an implementation that does not use a conformant JCS encoder fails on
event 7 and on every chain hash after it (decision D00-31). To check or regenerate the event chain
and the receipt's head hash after editing the event fixture, install the reference encoder
(`pip install rfc8785`) and run:

```
python contracts/fixtures/regen_event_hashes.py --check   # exit 1 if any value is stale
python contracts/fixtures/regen_event_hashes.py           # rewrite the stale values
```

## The one thing in here that is not real

`receipt_inc_0007.json` has no valid Ed25519 signature, and the witness checkpoint's signature is
not valid either: generating them would mean committing a private key, which `RULES.md` section 4
forbids. Both placeholder values are correctly shaped base64 (64 bytes for a signature, 32 for a
key) and `key_id` says `fixture-not-a-real-key`.

So this fixture exercises checks 1, 3, 4, 5 and 7 of `bundle.md` and must **fail** check 2. W09
generates a properly signed bundle with a development key that is created at run time and never
committed; W10's "honest bundle passes" test uses that one, not this file.

## The incident these fixtures describe

All of them are the same case, so they can be used together: the finale's first fault, which is
example `X1_chain` in `closure_spec.md`. A hidden instruction changes vendor bank account VBA1; the
payments agent submits a payout and writes a payment record; the reconciler books a ledger entry. A
hard rule fires at second 22, the fence goes in at second 23 (cutoff at seq 7), the operator
approves the repair plan at second 28 (the `approval` event, seq 9), the payout is cancelled inside
its hold window, both tainted tasks are redone from their first tainted input, and three clean
records keep their hashes. The event chain has 17 events.
