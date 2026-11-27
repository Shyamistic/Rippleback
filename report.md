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
