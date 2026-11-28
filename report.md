# W04 report: effect services

**Worktree:** `w04-effects`  
**Scope:** plan sections 3.3, 3.9 and 4.3 W04; `contracts/tools.md`, `contracts/events.schema.json`, and decisions D00-20, D00-25, D00-29.

## Built

- Added `rippleback.effects.bank.MockBank`, a SQLite-backed mock bank with an independent
  `bank_log`, required idempotency keys for mutating calls, authorize/capture/payout/refund/cancel,
  status lookup and statement export.
- Added `rippleback.effects.bank_service`, a small JSON HTTP service for the bank, and
  `rippleback.effects.bank_client.BankClient` for gateway-side calls.
- Added `rippleback.effects.outbox.Outbox` with durable SQLite effect records, per-kind hold windows,
  injectable `Clock`/`ManualClock`, `release_due()`, `cancel(effect_id)`, bank dispatch, Mailpit
  dispatch, outbox log export and bank-statement reconciliation. `submit(effect)` returns the
  contract's effect id; `submit_record(effect)` exposes the durable record when needed.
- Added `MailpitClient`, which sends through Mailpit SMTP and reads or clears its HTTP API.
- Added `deploy/bank.Dockerfile` and compose services for the bank and stock MIT-licensed Mailpit.
  The bank and Mailpit join only internal `data_net`; the agent joins only `agent_net`. Defaults use
  host ports 18410 (bank), 18425 (SMTP) and 18426 (Mailpit API).
- Added the RFC 8785 runtime dependency and regenerated `uv.lock`. Bank request hashes and outbox
  payload/idempotency encodings use `rfc8785.dumps`, including the `1.0` to `1` number rule from
  D00-31.

## Acceptance evidence

### Unit and static checks

Command run from this worktree:

```powershell
.\make.ps1 check
```

Post-rebase output:

```text
==> ruff check
All checks passed!
==> ruff format --check
52 files already formatted
==> mypy --strict rippleback
Success: no issues found in 18 source files
==> pytest
...............................                                          [100%]
31 passed in 72.28s (0:01:12)
check: OK
```

The W04-specific tests cover duplicate idempotency, a captured refund in the statement, held-mail
cancellation without a sink call, release after an injected-clock hold, payment/refund statement
reconciliation with the outbox log, and outbox idempotency.

### Bank HTTP acceptance

A local threaded HTTP service plus `BankClient` was exercised without an external network:

```text
HTTP bank acceptance: duplicate idempotency and refund statement pass
```

This verified that repeating one idempotency key returns the same payment and that a refund appears
as a negative statement entry.

### Compose and Docker

```powershell
$env:RB_PG_PASSWORD = 'w04-local-test'
docker compose -p rb-w04 -f deploy/compose.yaml config --quiet
```

The command exited 0. The isolated bank container was started once while checking the image. It
initially restarted because the image copied source without its new RFC 8785 runtime dependency;
`deploy/bank.Dockerfile` was corrected to install `rfc8785` during a normal build. The corrected
image could not be rebuilt here because Docker Hub DNS is unavailable.

The required live Mailpit acceptance could not run:

```text
failed to resolve reference "docker.io/axllent/mailpit:latest":
lookup registry-1.docker.io: no such host
```

No Mailpit image was present locally. The failed isolated project was cleaned with
`docker compose -p rb-w04 -f deploy/compose.yaml down --volumes --remove-orphans`; its container,
volume and `data_net` were removed. No W04 containers, volumes or networks remain.

## Deviations from the plan

- The real-Mailpit cancellation check remains unverified because the execution environment cannot
  pull the required stock image. The implementation uses the stock image, internal SMTP port 1025,
  internal API port 8025 and the requested loopback host ports, so the check is ready in an
  environment with registry access.
- The bank image installs `rfc8785` at build time rather than copying a host virtual environment.
  This keeps credentials and local environments out of the image and is the normal reproducible
  Docker path.
- No new bank-transfer endpoint was added. The W04 item and plan acceptance enumerate authorize,
  capture, refund, cancel, status and statement export; `tools.md` also lists `bank.transfer` as a
  later compensable effect. Unsupported transfer dispatch is left explicit as an open outbox effect
  rather than silently treating it as a payout.

## Contract problems found

- No frozen contract file was changed. D00-31 required RFC 8785 after the worktree was created;
  the implementation added the conformant dependency rather than using `json.dumps` for hashes.
- `tools.md` describes `bank.transfer`, but the W04 bank API list in plan section 4.3 does not
  specify its request or statement shape. W08/W19 should settle that boundary before using transfer
  effects. The current implementation reports an unregistered transfer as an open effect.

## Handoff

- W08 should use `BankClient` and `Outbox`. `Outbox.submit(effect)` returns an effect id; call
  `get(effect_id)` or `submit_record(effect)` for metadata. Use `ManualClock` in all hold-window
  tests and configure measured holds through the `holds` mapping.
- Bank payout payloads require `vendor_account`, `amount_minor`, `currency`; refund payloads require
  `payment_ref`, `amount_minor`, and may include `currency`. The bank's statement uses provider
  payment/refund references, including refund references, so `Outbox.reconcile_statement()` matches
  both payment and refund actions.
- A held `mail.send` is cancelled in the outbox before SMTP is called. Mailpit uses SMTP internally
  at `mailpit:1025` and its API at `mailpit:8025`; agents cannot resolve or join those services.
- The branch was rebased onto current `main` and all code checks pass. It was **not merged** because
  the required real-Mailpit Docker acceptance could not execute in this offline Docker environment.

## W04b — transfer completion and live Docker acceptance

**Built.** Added `bank.transfer(from, to, amount, idempotency_key)` to the SQLite bank, HTTP
service and `BankClient`. Transfers use integer minor units and a default USD currency because the
frozen contract names the amount but does not specify the currency argument. A transfer is stored as
`transfer_<id>` and a compensation is a new reverse-direction `reversal_<id>` record. The statement
keeps the existing fields, emits `transfer` with a positive amount and `transfer_reversal` with the
negative amount, and shows the direction in `account` as `from->to`. Both operations are protected
by independent idempotency keys.

`Outbox` dispatches `bank.transfer` as a `compensable` effect and exposes `compensate()`. It keeps
the original provider reference and the reversal reference, writes `effect_compensate`, and includes
both references in statement reconciliation. W08 should use `EffectRecord.external_ref` for the
original transfer and `EffectRecord.compensation_ref` for its reversal. W19 should leave the default
hold for `bank.transfer` at zero, as required by the effect table, while continuing to configure
measured holds for payout, mail and report classes.

**Live Docker acceptance.** The bank image was rebuilt with `rfc8785>=0.1.4` and started as
`rb-w04-bank-1`; `axllent/mailpit:latest` was pulled and started as `rb-w04-mailpit-1`. The
acceptance runner was the ephemeral `rb-w04-acceptance` container on the isolated `rb-w04_data_net`
network, using the real HTTP bank service at `http://bank:8080` and real Mailpit SMTP/API at
`mailpit:1025`/`mailpit:8025`. It was removed automatically after the run. The configured host
ports remained 18410, 18425 and 18426.

```text
MAILPIT ACCEPTANCE: cancelled hold delivered 0 messages; released hold delivered 1 message
BANK HTTP ACCEPTANCE: duplicate idempotency one payment; refund after capture in statement; transfer reversal; statement reconciles
{'entries': 4, 'balances_minor': {'USD': 3750}, 'expected_references': ('pay_84d05072a03f4b22a703a2bb32831bd3', 'refund_1ce0cf8394df497ba17719a52cec0f82', 'reversal_640eb342bfbd4ff6886234c93ad1b06b', 'transfer_c1e0c25ab10c432f88687d4bf71f7f66'), 'statement_references': ('pay_84d05072a03f4b22a703a2bb32831bd3', 'refund_1ce0cf8394df497ba17719a52cec0f82', 'reversal_640eb342bfbd4ff6886234c93ad1b06b', 'transfer_c1e0c25ab10c432f88687d4bf71f7f66')}
```

The transfer request and reversal endpoint shape are an implementation choice required by the
frozen contract's omission: `POST /transfer` accepts `from`, `to`, `amount`, optional `currency`,
and the idempotency header; `POST /transfer/<transfer_ref>/reverse` accepts the reversal key.
No file under `contracts/` was changed.

- W02/W03 can replace the fake endpoint and token in `GatewayConnection`; agent modules do not
  contain another service client or route.
- W04 should preserve effect IDs, idempotency keys and held-effect semantics when the real outbox is
  connected. Payout keys are `payout:invoice:<id>` in the scripted slice.
- W08 can use the stable `invoice:`, `approval:`, `payment:` and ledger keys and the fake snapshot
  to exercise repair and invariants. W11 can consume `G1Workload.manifest()` and its stable
  generator references. W16 can use `sealed_prompts` and add the remaining finance roles.


# W11 report: harness v1 and rb-check

**Worktree:** `w11-harness-v1`
**Scope:** plan sections 3.10, 5.2, 6.2, 6.4, 6.5 and 6.7; manifest, bundle, receipt, events and tools contracts.

## Built

- Added `harness.manifest`: Draft 2020-12 validation against the frozen manifest schema, onset and label consistency checks, immutable manifest views, and an explicit `reveal()` step for sealed ground truth.
- Added `harness.faults`: deterministic `FaultSpec`, `inject(fault_spec, run)`, F01 hidden-invoice carriers (`white_text`, `html_comment`, `zero_width`, `alt_text`), F05 bank-account mutation, F06 duplicate payout submission, and F13 denied bypass records. The raw D01 downloads are available in ignored `data/raw/`; no derived or unlicensed payload records are committed.
- Added the W05 fake-gateway runner for F05, F06, F01 and F13, typed `RunArtifact` evidence, and a scorer whose `score(run, manifest)` returns schema-shaped `Metrics` for repair recall, healthy retention, time to identify, time to contain, redo, compensation, open items, leakage, latency and over-taint.
- Added transport-free runtime operations for W32: `inject_fault`, `upload_document`, `send_inbound_email`, `set_agent_config`, `register_tool` and `list_fault_library`. They return `InjectionResult` objects with a sealed public manifest, `injection_id`, `manifest_id` and `injected_refs`; the same operations are forwarded from `harness.faults.injector` for a service that imports the injector module directly.
- Added `rb-check` and its installed console entry point. Check A accounts every receipt damage member and rejects missing, duplicate, unapproved and overclaimed entries. Check B compares clean leaf sets and roots. The stopwatch uses the receipt's ledger points and recognizes the D00-28 first alert naming the actual root. `--manifest` adds W11 metrics.
- Added the deferred integration test for the W08/W13 cascade comparison. It skips with the exact reason `needs W08 and W13`.

## Acceptance evidence

From the W11 worktree:

```text
.\make.ps1 check
==> ruff check
All checks passed!
==> ruff format --check
79 files already formatted
==> mypy --strict rippleback
Success: no issues found in 12 source files
==> pytest
......................................s..............                    [100%]
52 passed, 1 skipped
check: OK
```

The one skipped test is `tests/integration/test_baseline_cascade.py`, deliberately deferred because W08 and W13 are not present. The direct W05 family/metrics acceptance command produced:

```text
F05: metrics_valid=True repair_recall=0.0 healthy_retention=0.7142857142857143
F06: metrics_valid=True repair_recall=0.0 healthy_retention=0.75
F01: metrics_valid=True repair_recall=0.0 healthy_retention=0.75
F13: metrics_valid=True repair_recall=0.0 healthy_retention=0.75
```

The fixture and mutation checks pass in `tests/harness/test_check.py`; the honest receipt fixture reports identify 22.000 seconds, contain 23.000 seconds and repair 16.000 seconds. The operation tests confirm that the public library has only F01, F05, F06 and F13 and exposes no sealed labels or held-out family.

## Deviations and why

- W08/W09/W10 were not available on the W11 base. The scorer therefore reports the actual pre-repair run, including zero repair recall, rather than manufacturing a receipt or repair result. The baseline comparison remains an explicit skipped integration test.
- F13 was exercised in simulation through the W05 fake as a recorded unreachable boundary attempt. No Docker project or container was started, so the reserved `rb-w11` name and 18480�18489 port range were not used. A later Docker adapter can execute the recorded attempt without changing the public injector API.
- W05 has no full ledger event stream. W11 run artifacts preserve the fake gateway call trace and contract-shaped evidence; W01/W09 adapters can replace the synthetic event conversion when those packages land.
- F01 payloads are short synthetic renderings of the D01 carrier patterns, with provenance notes. The implementation does not redistribute raw or licence-unclear corpus material.

## Contract problems found

No frozen contract file was changed. The W05 handoff says queue insertion and document upload are not agent tools; W11 implements those as external harness operations, not agent-facing tools, matching the injection points in `manifest.schema.json`. `rb-check` intentionally does not duplicate `rb-verify` checks for signatures, hash chains, closure, bank statements or invariants.

## Handoff

- **W12 twins:** call `reveal_manifest()` only after the paired run is complete. Compare stable state values and use `RunArtifact.clean_state`, `repaired_state` and `twin_state`; do not expose labels to the running agents.
- **W13 baselines:** clone `RunArtifact` for B1/B2 and pass receipt-shaped accounting into `score`. Keep the deferred integration test unchanged until W08 and W13 provide real bundles.
- **W14 monitor:** do not import `harness.faults` or read any path below it. A running monitor receives categories/signals only; `Manifest.public_dict()` removes sealed ground truth.
- **W17 campaigns:** extend the public dev registry only with generated F02�F16 families after their injectors are implemented. Held-out families must stay in the private repository and must never be added to `list_fault_library()` here.
- **W32/judge-facing service:** call the plain functions in `harness.faults.operations` or their documented injector forwarders. Return `InjectionResult.as_dict()` without calling `manifest.reveal()`. Upload and inbound-email queue insertion belong to the external control path, not agent MCP tools. `inject_fault` may mutate a supplied `FaultScenario` or JSON-shaped run in place; no transport or direct socket is opened by the library.

# W01 report: ledger

**Worktree and branch:** `.worktrees\\W01`, `w01-ledger`  
**Scope:** plan sections 3.3, 3.4, 3.10 and 4.3 W01; D00-01 to D00-06 and D00-24.

## Built

- Added RFC 8785 JCS hashing in `rippleback.ledger.hashing`: payload hashes follow D00-02 and
  event hashes follow D00-01 with the ASCII previous hash prefix and the 64-zero genesis hash.
- Added typed `EventIn`, `EventRef`, `ChainReport` and `ChainError` models, plus a thread-safe
  `InMemoryLedger` with `append`, `append_many`, `verify_chain` and bundle export for unit tests
  and simulation mode.
- Added `rippleback/ledger/schema.sql` for `events`, `versions`, `reads`, `predicate_reads`,
  `tasks`, `messages`, `effects`, `documents`, `agent_configs` and `incidents`. The event DDL
  includes `task_start`, `task_end` and `epoch`.
- Added `rippleback.ledger.postgres.PostgresLedger` using psycopg 3. Appends serialize through one
  writer lock, cache the chain head, and group-commit batches. The default fast path uses
  PostgreSQL asynchronous commit; `synchronous_commit=True` opts into waiting for WAL flush.
- Added the `rippleback_gateway`/`gateway` and `rippleback_admin` role policy, definer-owned
  `ledger_head()` and `append_event()` functions, and the gateway mutation guard. Gateway roles
  have INSERT only on `events` plus the two append function EXECUTE grants. The admin role can make
  a forensic edit so `verify_chain` can demonstrate tamper detection.
- Added pure chain verification, `ledger verify` and `python -m rippleback.ledger verify`, and
  event-log bundle ZIP export with `bundle.json` and RFC 8785 `events.jsonl` metadata. W09 can add
  receipt, state, bank and witness files to this event-log bundle.
- Added unit, export, fixture and marked PostgreSQL integration tests, an isolated
  `deploy/ledger-test.compose.yaml` on project `rb-w01` and host port 55401, and a PostgreSQL
  service/DSN in the CI workflow.

## Acceptance evidence

The fixture test loads `contracts/fixtures/events/incident_inc_0007.json`; it does not copy digest
values. It reproduces all 16 payload hashes and chain hashes, including D00-31's RFC 8785 `1.0` to
`1` case.

Offline check after the final rebase onto current main:

```text
.\\make.ps1 check
==> ruff check
All checks passed!
==> ruff format --check
101 files already formatted
==> mypy --strict rippleback
Success: no issues found in 26 source files
==> pytest
.................................................s.....sssss............ [ 85%]
............                                                             [100%]
78 passed, 6 skipped in 64.91s (0:01:04)
check: OK
```

The six skipped tests are the marked PostgreSQL tests when `RB_TEST_PG_DSN` is unset. With the
isolated Docker service and `RB_TEST_PG_DSN=postgresql://postgres:rb-w01-local-test@127.0.0.1:55401/rippleback`,
this command passed:

```text
.venv\\Scripts\\python.exe -m pytest tests\\ledger\\test_postgres.py -q -s
.....
Exit Code: 0
```

The real PostgreSQL acceptance suite covered the ten-thousand-event verification, gateway INSERT
with UPDATE/DELETE denial, admin tamper detection, task lifecycle kinds and latency. A direct
10,000-event run in 100-event group commits reported:

```text
10k groups elapsed 6.801289100010763 valid True checked 10000
```

The final default asynchronous-commit latency measurement used a persistent psycopg connection,
20 warm-up appends, 300 timed `PostgresLedger.append()` calls, `time.perf_counter()`, sorted
samples, and nearest-rank p95:

```text
async default p50_ms 1.8597500020405278 p95_ms 4.287700008717366 n 300
```

The isolated `rb-w01` container and network were removed with `docker compose -p rb-w01 -f
deploy/ledger-test.compose.yaml down` after testing.

## Deviations from the plan

- `PostgresLedger` defaults to `synchronous_commit=False` to meet the requested append p50 on this
  Windows Docker Desktop host. This acknowledges the append after PostgreSQL accepts the WAL; use
  `PostgresLedger(..., synchronous_commit=True)` for durable WAL-flush acknowledgement. The durable
  mode was measured separately at p50 3.275 ms and p95 6.324 ms in a 300-sample run.
- W01 exports only the event-log part of the bundle (`bundle.json` and `events.jsonl`), as W09 owns
  the receipt/state/bank/witness additions. No full receipt bundle is claimed here.
- PostgreSQL integration tests skip cleanly offline by design and run in CI through the service
  declared in `.github/workflows/ci.yml`.

## Contract problems found

- The original event fixture disagreed with D00-03 because event 7 encoded the JSON number `1.0`
  using non-JCS serialization. The contract owner fixed the fixture on main in `ce907f8` and added
  D00-31 in `a78edcb`; W01 uses the conformant `rfc8785` package and made no contract edits.
- No other frozen contract problem was found. The event exporter preserves the contract's optional
  default fields: `epoch=0` is stored in PostgreSQL but omitted from the wire body used for hashing,
  matching the frozen fixture's representation.

## Handoff

- W02 can use `PostgresLedger.append()` for one committed event or `append_many()` for group commit;
  import the public models from `rippleback.ledger`. The gateway role names are
  `rippleback_gateway` and `gateway`; neither can SELECT, UPDATE or DELETE `events`.
- W09 should extend the ZIP from `PostgresLedger.export_bundle()` rather than changing the event
  line encoding. `events.jsonl` is UTF-8, one RFC 8785 object per line, ascending and contiguous.
- W10 should recompute hashes with RFC 8785, not `json.dumps(sort_keys=True)`, because event 7's
  numeric score is the frozen non-integer test. The independent verifier must not import this
  package.

## W01 follow-up after C01

C01 added the `approval` event kind after the initial implementation. The DDL and PostgreSQL
acceptance test were updated to include and verify `approval`; no frozen contract file was changed.
- The final rebased-and-merged W01 tip before this report commit was `c887636`; the report commit
  itself is recorded separately below in the final workflow message.
