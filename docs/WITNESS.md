# The head-hash witness (W23)

A separate process, `rippleback/witness/`, with its own Ed25519 key, its own storage and its own
container (`deploy/compose.witness.yaml`, `deploy/witness.Dockerfile`). It looks at the ledger,
and when the head has moved it signs `{checkpoint_id, gateway_id, seq, head_hash, observed_at,
witness_public_key}` (JCS, `contracts/bundle.md` section 6). `rb-verify` checks those checkpoints
against the ledger an auditor is given.

## What it does

- Reads `public.events` with its own database role, `rb_witness`, which has SELECT on that table and
  nothing else (`deploy/witness/create_role.sql`). The gateway holds no credential of the witness,
  and the witness holds none that can write.
- Before it signs a head it recomputes every payload hash and event hash from the event bodies,
  checks that the chain extends its last checkpoint, and re-reads the event at its last checkpoint.
  The package imports nothing else from `rippleback` (a test enforces it) and re-implements the
  hash rule from `contracts/events.schema.json`, so it does not share code with the gateway.
- If any of that fails it sets an alarm and signs nothing more, for good: a witness that signed a
  rewritten history would vouch for the rewrite. `/health` shows the alarm.
- HTTP on port 8090: `GET /pubkey`, `GET /checkpoints[?gateway_id=]` (JSON lines, what
  `rb-verify --witness` reads), `GET /health`, `POST /observe` (look now; it only ever reads).
  The loop looks every `RB_WITNESS_INTERVAL` seconds (default 5).
- The private key is created on first start in the witness's own volume (mode 0600) and is never
  served. A restart reloads its checkpoints from the volume.

## What `rb-verify --witness` checks

`rb-verify BUNDLE.zip --pubkey KEY --witness http://HOST:PORT/checkpoints?gateway_id=ID
--witness-pubkey WITNESSKEY` (the extension is `contracts/bundle.md` section 8, D00-64). The
verifier takes the host's checkpoints for the bundle's gateway and range, and fails check 1 when
the head hash at a checkpoint's `seq` differs from the one recomputed from the bundle's events
(`E_WITNESS_MISMATCH`), when none are left, when the host lacks a checkpoint the receipt cites, when
the key is not the pinned one or is the receipt key, or when a signature does not verify.
`verify/` does not import `rippleback`; it was extended from `contracts/bundle.md` alone.
Pin the key from the witness's `/pubkey` over a channel the gateway does not control (D00-50).

## What a same-host witness protects against, and what it does not

The overlay runs the witness on the same Docker host as the gateway, so it can be tested and shown.
That placement protects against less than D00-50 intends, which is a different cloud account.

Protects against:
- Rewriting history the witness has already signed, including the strongest form: edit one event
  and recompute every later hash so the chain is consistent. The old checkpoint's head hash no
  longer matches. The gateway's receipt key does not help the attacker, because the witness key is
  a different key. The real-stack test does exactly this as the ledger owner.
- Truncating the ledger below the last checkpoint.
- A gateway vouching for itself: a checkpoint signed by the receipt key is rejected.
- A bundle that looks right only because the verifier trusts keys inside the bundle: the witness
  key is pinned by the verifier, not read from the bundle.

Does not protect against:
- Events after the last checkpoint. Anything written and rewritten inside one interval (default 5
  s), or after the witness stopped, is not covered. The verifier does not warn about an uncovered
  tail.
- Tampering before the witness first looks. It signs what it sees.
- Anyone who controls the witness host. On one Docker host, a user who can run `docker` can read the
  witness volume and key, sign a forged history, delete `checkpoints.jsonl` (a bundle then verifies
  with "no witness checkpoints", a warning unless `--strict-warnings`), or stop the process. A
  separate account or machine removes these; the overlay does not.
- A compromised witness database view: it signs whatever the role returns. A reader that lies is
  not detected by the witness; only the chain check and the gateway's own checks apply.
- Events the gateway never wrote to the ledger (bypass traffic). The witness only sees the ledger.
- Availability. If the witness is down, nothing new is countersigned. `rb-verify --witness` against
  an unreachable host exits 2.

## Result on the real Postgres ledger (4 Dec 2026)

`deploy/witness/run_stack_test.ps1` waits for 3 GB free RAM, brings up `postgres` and `witness` of
project `rb-r4` (Postgres 16 on 55417, the witness on 18600), installs the ledger schema, creates
the `rb_witness` role, runs `pytest tests/witness` and takes the stack down with `-v`.
Result: 9 passed (8 in process, 1 on the stack).

The stack test appends the 17 events of `contracts/fixtures/events/incident_inc_0007.json` to the
real ledger (the resulting hashes equal the fixture's), calls `POST /observe` (checkpoint
`cp_0001` at seq 17), builds a signed bundle from the ledger's events and the witness's served
checkpoints, and runs `rb_verify.cli.main` with `--witness` and the pinned witness key.
1. Honest bundle: exit 0, check 1 `pass`.
2. As the ledger owner it edits event 5 and recomputes the hash of events 5 to 17, exports the
   events, re-signs the receipt with the receipt key (a gateway that cooperates with the edit) and
   runs the same command: exit 1, check 1 `E_WITNESS_MISMATCH`.
3. The same edited bundle with no witness checkpoints: check 1 is not `fail`. Only the witness
   caught the edit.
4. The witness's next look refuses to sign: `/health` shows `status: alarm` and "the event at
   witnessed seq 17 was rewritten".

What this ran on: the real Postgres ledger and the real witness container, an in-process
`rb-verify`, a ledger holding the fixture incident rather than the gateway's own output. The
full gateway stack did not run, and neither did the witness on a different account.
