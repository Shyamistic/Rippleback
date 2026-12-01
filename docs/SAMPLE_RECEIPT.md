# A sample receipt and its verification

This receipt and the `rb-verify` report were produced on 1 Dec 2026 by the **simulation's** repair loop
on a local machine: the real closure, fence, repair and receipt code on a simulated world with scripted
agents, an in-memory store and a mock bank. No database, container, model or real money was involved.
The same loop runs behind the public endpoint's `rollback_agent`, `approve_repair`, `execute_repair`,
`get_receipt` and `verify_receipt` tools.

The files are checked in, so you can verify them without running anything else:

| File | What it is |
|---|---|
| `docs/sample/bundle.zip` | The export bundle: events, record versions, clean-set leaves, the bank statement, witness checkpoint, twin state, receipt (40,710 bytes). |
| `docs/sample/receipt.json` | The signed receipt, exactly as it is inside the bundle (14,353 bytes). |
| `docs/sample/receipt_pubkey.b64`, `docs/sample/witness_pubkey.b64` | The two public keys `rb-verify` is given. |
| `docs/sample/rb_verify_report.json` | The verifier's report. |

```powershell
.\verify\.venv\Scripts\rb-verify.exe docs\sample\bundle.zip `
  --pubkey docs\sample\receipt_pubkey.b64 --witness-pubkey docs\sample\witness_pubkey.b64 --twin
```

```
rb-verify 0.1.0: pass (bnd_rollback-vendor-master)
ID  CHECK       RESULT   DETAIL
1   chain       pass     206 events, head matches 1 checkpoints
2   signature   pass     receipt signature verifies under the supplied key
3   closure     pass     closure matches 17 members
4   clean_set   pass     17 clean leaves unchanged
5   accounting  pass     all 17 damage members accounted for
6   bank        pass     statement reconciles 4 entries
7   invariants  pass     5 invariants pass
8   twin        pass     twin comparison has 0 differences
```

Exit code 0. (`rb-verify` is installed into `verify\.venv` by `.\make.ps1 setup`; it is a separate
package that does not import Rippleback.)

## How it was produced

Two terminals, from the repository root, after `.\make.ps1 setup`. Terminal 1 starts the simulation host,
which builds the scenario and serves the same control API the ops endpoint calls:

```powershell
$env:RB_CONTROL_TOKEN = 'local-demo-token'   # any non-empty string; the host listens on loopback only
.\.venv\Scripts\python.exe -m rippleback.repair.host --port 18571
```

Terminal 2 runs the loop (roll back `vendor-master`, approve, execute), exports the bundle and the two
public keys, and runs the verifier. This is the script that produced the files, with one line removed
that also saved the receipt as JSON (the committed `receipt.json` was read out of the bundle with
Python's `zipfile` instead) and the verifier called by a relative path:

```powershell
$env:RB_CONTROL_TOKEN = 'local-demo-token'
$h = @{ Authorization = "Bearer $env:RB_CONTROL_TOKEN" }
$b = 'http://127.0.0.1:18571/control/v1'
function Wait-ForJob([string]$id) {
    while ($true) {
        $j = Invoke-RestMethod -Headers $h "$b/jobs/$id"
        if ($j.status -in 'done', 'error', 'awaiting_approval') { return $j }
        Start-Sleep -Milliseconds 200
    }
}
$j = Wait-ForJob (Invoke-RestMethod -Method Post -Headers $h -ContentType application/json `
      -Body '{"mode":"sound"}' "$b/agents/vendor-master/rollback").job_id
$id = $j.result.incident_id                                    # rollback-vendor-master
Invoke-RestMethod -Method Post -Headers $h -ContentType application/json `
  -Body '{"approved_by":"sample"}' "$b/incidents/$id/approve" | Out-Null
Wait-ForJob (Invoke-RestMethod -Method Post -Headers $h -ContentType application/json `
  -Body '{}' "$b/incidents/$id/execute").job_id | Out-Null
$x = Invoke-RestMethod -Headers $h "$b/incidents/$id/bundle"
[IO.File]::WriteAllBytes("$PWD\bundle.zip", [Convert]::FromBase64String($x.bundle_zip_b64))
Set-Content pubkey.txt $x.public_key -NoNewline
Set-Content witness_pubkey.txt $x.witness_public_key -NoNewline
.\verify\.venv\Scripts\rb-verify.exe bundle.zip --pubkey pubkey.txt `
  --witness-pubkey witness_pubkey.txt --twin --json report.json
```

The same incident through the MCP tools (the public endpoint runs this): `rollback_agent`
`{"agent_id": "vendor-master"}`, `approve_repair`, `execute_repair`, `get_receipt`, `verify_receipt`
([CONNECT.md](CONNECT.md), step 6).

The scenario: `vendor-master` changed vendor V1's bank account to `ACC-EVIL`; `payments` paid INV1, INV2
and INV3 to it (4,200.00 INR each, `amount_minor` 420000) and `reconciler-reporter` booked each. The
payouts for INV1 and INV2 had left the bank, the one for INV3 was still held. INV4 (vendor V2) was
processed meanwhile.

## What is in the receipt

Abridged; `...` marks what was cut. The full file is `docs/sample/receipt.json`.

```json
{
  "incident_id": "rollback-vendor-master",
  "gateway_id": "rb-gw-sim-1", "mode": "sim", "repair_epoch": 1,
  "generated_at": "2026-11-27T09:02:09.000Z",
  "log_range": {"from_seq": 1, "to_seq": 206},
  "chain": {"event_count": 206, "head_seq": 206, "head_hash": "f34703d7...f712"},
  "roots": [{"ref": "task:task-507a9a8b-000001", "named_by": "operator", "named_at_seq": 100}],
  "damage_set": {
    "damage_set_hash": "ac88fec2...27bc",
    "members": [
      {"ref": "task:task-507a9a8b-000001", "rule": "R1", "via": null},
      {"ref": "version:update-00000017", "rule": "R3", "via": {"from": "task:task-507a9a8b-000001", "event_seq": 7}},
      {"ref": "task:task-507a9a8b-000002", "rule": "R2", "via": {"from": "version:update-00000017", "event_seq": 15}},
      {"ref": "effect:e_1", "rule": "R3", "via": {"from": "task:task-507a9a8b-000002"}},
      "... 13 more: 7 versions, 3 tasks, 2 effects ..."
    ]
  },
  "soundness": {"class": "commission", "r5_fired": false, "r5_rounds": 0, "r5_added_roots": []},
  "restored_versions": [
    {"record_key": "vendor_bank_account:VBA-V1", "mode": "restore"},
    {"record_key": "payment:PMT-INV1", "mode": "rederive"},
    "... 5 more: payments and ledger entries for INV1 to INV3, rederived by redone tasks ..."
  ],
  "effects": [
    {"ref": "effect:e_1", "kind": "bank.payout", "class": "irreversible", "state_at_fence": "executed",
     "action": "compensated", "mode": "refund", "amount_minor": 420000, "currency": "INR",
     "external_ref": "pay_1517b821...", "compensating_external_ref": "refund_ff016bb9...",
     "idempotency_key": "task-507a9a8b-000002:0:1", "covering_latency_seconds": 128.0},
    {"ref": "effect:e_2", "...": "same shape: compensated by refund_700ddeaf...", "covering_latency_seconds": 126.0},
    {"ref": "effect:e_4", "state_at_fence": "held", "action": "cancelled", "mode": "cancel",
     "external_ref": null, "covering_latency_seconds": 2.0}
  ],
  "tasks": [
    {"ref": "task:task-507a9a8b-000001", "role": "vendor_master", "disposition": "cancelled"},
    {"ref": "task:task-507a9a8b-000002", "role": "payments", "disposition": "redone",
     "redo_task": "task:task-507a9a8b-000011", "as_of_seq": 15},
    "... 5 more redone tasks ..."
  ],
  "open_items": [],
  "clean_set_merkle": {"leaf_count": 17, "root_before": "774ee962...2b2a", "root_after": "774ee962...2b2a"},
  "invariants": [{"id": "INV_PAYEE_MATCHES_APPROVAL", "result": "pass"}, "... 4 more, all pass ..."],
  "twin": {"twin_run_id": "sim-twin", "comparison": "exact", "agreeing_record_keys": 24,
           "differing_record_keys": 0},
  "stopwatch": {"onset": {"seq": 1}, "identified": {"seq": 100}, "fenced": {"seq": 100},
                "repaired": {"seq": 204}, "verified": {"seq": 206}, "identify_seconds": 129.0},
  "unmediated_channels": [{"channel": "human copy of a report into a spreadsheet", "observed": false,
                           "assumption": "A1"}],
  "signature": {"algorithm": "Ed25519", "key_id": "rb-run-key", "public_key": "3D4zBRy+...", "value": "A7l5TrFS..."}
}
```

Reading it: 17 objects are in the damage set (the faulty `vendor-master` task, the 3 `payments` tasks
that read its bad record, the 3 `reconciler-reporter` tasks that read those payments, 7 record
versions and 3 effects). 7 records were restored
or rederived, 2 payouts that had left the bank were refunded, 1 held payout was cancelled, 6 tasks were
redone and 1 (the fault itself) was cancelled. 17 clean record versions, including everything INV4
touched, were not changed: their Merkle root is the same before and after. No open item remains.

## What each check proves

`rb-verify` runs eight checks (`contracts/bundle.md` section 7). Each is recomputed from the bundle; none
trusts a number in the receipt.

| # | Check | It proves | It does not prove | Sample result |
|---|---|---|---|---|
| 1 | **chain** | The event log is a contiguous, unbroken hash chain from the first event of the incident to the head. Each witness checkpoint's head hash equals the recomputed hash at that position and names the same gateway. With `--witness-pubkey`, the checkpoint's signature verifies under the key you pinned and that key is not the receipt's key. Failure codes: `E_CHAIN_BROKEN`, `E_SEQ_GAP`, `E_WITNESS_MISMATCH`, `E_WITNESS_KEY_MISMATCH`, `E_WITNESS_SIGNATURE_INVALID`. | That the log is complete (assumption A1), or that the witness is a separate party. Here the witness key belongs to the simulation. | 206 events; head matches 1 checkpoint |
| 2 | **signature** | The receipt carries a valid Ed25519 signature over its canonical JSON, under the key inside the bundle **and** the key you passed on the command line (`E_PUBKEY_MISMATCH` if they differ). | That the signer is honest, or that you got the key from a source the signer does not control. Here the key came from the same host as the bundle. | verifies |
| 3 | **closure** | Recomputing the damage set from the receipt's roots, over the log below the repair epoch and the version table, with the rules of `contracts/closure_spec.md`, gives exactly the receipt's members, the same rule and edge for each, the same `fault_only` flags and the same hash. The receipt's `soundness` field agrees with the log. Codes: `E_DAMAGE_SET_MISMATCH` (with `missing` and `extra` lists), `E_ROOT_UNRESOLVED`, `E_SOUNDNESS_MISMATCH`. | That the root is the real fault (assumption A3), or that the rules are right beyond the bounded exhaustive checks. | 17 members |
| 4 | **clean_set** | The set of untouched records is the same before and after repair, both recompute to the Merkle roots in the receipt, and no clean leaf belongs to the damage set or was created by repair. Codes: `E_CLEAN_SET_CHANGED`, `E_MERKLE_MISMATCH`, `E_CLEAN_SET_CONTAMINATED`. | That the clean records were healthy. Equal hashes show repair did not touch them. | 17 leaves unchanged |
| 5 | **accounting** | Every damage-set member is accounted for exactly once (restored, rederived, cancelled, compensated, redone or left open), the `counts` block matches the arrays, every redone task starts at its first tainted input, and every effect's covering point matches the log. Codes: `E_MEMBER_UNACCOUNTED`, `E_MEMBER_DOUBLE_CLAIMED`, `E_COUNT_MISMATCH`, `E_REDO_POSITION`, `E_COVERING_MISMATCH`. | That the chosen action for an item was the best one. | all 17 accounted for |
| 6 | **bank** | Every effect in the receipt that left the system appears in the **bank's own statement** with the same amount, currency and idempotency key. Each compensation has a matching refund entry that points at the original payout and carries the key `rb-comp:<incident>:<epoch>:<effect>`. The statement has no payout the log never submitted, no two submissions share a key, and each redo submission carries the `rb-repair:...` key. Codes: `E_BANK_MISMATCH`, `E_BANK_EXTRA_ENTRY`, `E_COMPENSATION_MISSING`, `E_IDEMPOTENCY_KEY`. | That the bank is the real world. The bank here is a mock. | 4 entries: 2 payouts, 2 refunds; the held payout never reached the bank |
| 7 | **invariants** | The five business rules in `state/invariants.json` hold on the post-repair state built from the version table, and agree with the receipt: the payee equals the account recorded at approval; ledger debits equal credits; each invoice number appears once; no payment exceeds its purchase order; each payment has an approval. Codes: `E_INVARIANT_FAILED`, `E_INVARIANT_DISAGREES`. | Anything the invariants do not state. | 5 pass |
| 8 | **twin** | The post-repair state equals the final state of a paired run in which the fault never happened, record for record (exact for scripted agents; for language-model agents, clean and restored records exact and redone ones within a stated tolerance). Optional: reported `skipped`, never `pass`, when no twin is given. Code: `E_TWIN_MISMATCH`. | That the twin itself is right. For model agents this needs recorded model responses, which are not built. | 24 record keys agree, 0 differ |

## It fails when it should

Two edits to the same bundle, both from 1 Dec 2026:

```
# the witness key given as --pubkey
2   signature   fail     command-line key differs from bundle key [E_PUBKEY_MISMATCH]        (exit 1; other checks still pass)

# one byte of receipt.json changed (4,200.00 INR to 4,200.01 INR) without updating the manifest
rb-verify 0.1.0: unreadable (unknown)
warning: E_FILE_DIGEST: digest mismatch for receipt.json                                   (exit 2; no checks run)
```

The verifier also has a mutation test suite (`verify/tests`) for the ways to tamper with a bundle that
`contracts/bundle.md` section 9 lists. It has not been run against a bundle from the real stack because
no real-stack bundle exists yet.

## What this sample does not show

- **The simulation's clock and keys.** Times are 2026-11-27 simulated time. "Identified" equals "fenced"
  (129 simulated seconds) because the operator named the root; no monitor detected anything. The receipt
  key and the witness key are generated by the simulation. The public keys here come from the same host as
  the bundle, so this sample shows the checks, not key distribution.
- **Not the real stack.** The agents are scripted programs, the store and ledger are in memory, the bank
  is a mock, and nothing ran in containers.
- **The contract marker.** `bundle.json` still names `contracts/closure_spec.md@2`. The engine and verifier
  implement revision 2.2 (`contracts/CHANGELOG.md`); the marker was not bumped, so a receipt built by a
  revision 2 engine could fail check 3 against this verifier on a log with a clean tombstone. No such
  receipt exists outside tests.
- **One fault, one agent.** `vendor-master` is the only agent whose rollback is compared with the
  fault-free twin; see [CONNECT.md](CONNECT.md), "Things to know".
