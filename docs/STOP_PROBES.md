# Stop probes (W22)

Four probe classes after SOUNDGATE's (arXiv 2607.14166), reimplemented from its description, run
on the real `GatewayCore`, the real store and the real outbox, **in one process** (the simulation
`World`, with a mock bank and scripted agents). They did not run on the Docker stack, with LLM
agents, or over HTTP.

Each probe starts two to four agents doing multi-step work (debit one account record, credit
another, pay out), stops or contains the network at a random call, lets the agents run on, then
checks that containment stopped at a safe point and that no multi-step work is left half done.
The code is `harness/probes/stop.py`; the run is `python -m harness.probes --probes 500`.

| Class | What it does | What must hold |
|---|---|---|
| `sibling_leak` | a hold on a task while its sibling calls are in flight, a freeze of `bank.payout`, or a safe-point halt, at a random call | no write or effect of the contained scope commits after the stop returns; no effect is released while stopped; held effects release after the stop is lifted; a halt starts no new task; a hold does not stop another task |
| `replay_double_execution` | a hold, quarantine, agent freeze or halt at a random call; the agent replays refused calls until the stop is lifted, then replays successful calls again | each leg applies once and each payout is accepted once (one outbox row and one `effect_submit` per key); both transfers finish; the bank receives two payouts |
| `cancellation_orphan` | one agent's task is cancelled at a random call (quarantine, end the task, then repair with the task as the root) | the half-done transfer is gone (both accounts at their start value), no effect of the task is live, the other agent's transfer is intact |
| `timeout_zombie` | the client gives up on calls at random moments (`asyncio.wait_for`, 0.4 to 6 ms) while a halt lands | a call the client gave up on has no effect at all, or is fully recorded (`tool_call`, its `write` and `effect_submit` events, `tool_result`) before the halt returns; nothing commits after the halt returns; a client that retries a payout it gave up on, under the same key, does not pay twice; every `tool_call` has a `tool_result`; ledger, store and outbox agree (D00-68) |

## Result

500 probes, 125 per class, seed 20261204, four workers, 24 seconds. The file with every probe is
`docs/stop_probes_500.json`.

| Class | Probes | Violations |
|---|---:|---:|
| `sibling_leak` | 125 | 0 |
| `replay_double_execution` | 125 | 0 |
| `cancellation_orphan` | 125 | 0 |
| `timeout_zombie` | 125 | 23, in 23 probes |

**The 23 violations have one cause, and the count varies from run to run** (25 and 23 in two runs
with the same seed) because it depends on where the timeout lands. In each, a call the client gave
up on left an effect in the outbox with no `effect_submit` event in the ledger: "effect(s) are in
the outbox with no effect_submit in the ledger". Cancelling `GatewayCore.call_tool` after the
effect server has committed the effect and before the gateway appends its events
(`rippleback/gateway/pipeline.py`, `_forward` then `_finish` and `_commit`) leaves a held payout
that the ledger never recorded. It would release at the end of its hold window, and the closure,
the fence and the receipt cannot see it. The stores write before the ledger does, which
`R2a` listed as the crash window between store commit and gateway append; this shows a
cancelled call opens it as well as a crash does. No probe found a call that committed after its
client quit, a commit after a halt, or a `tool_call` without a `tool_result`.

This is a finding in the gateway, not in the probe, and the probe was not changed. What it does
not establish: the probe cancels the coroutine awaiting `call_tool`, which is stronger than an HTTP
client disconnect. Whether the HTTP server cancels the handler when a client disconnects was not
tested here. A fix would shield the forward-and-commit section of `call_tool` from cancellation
(or log the intent before forwarding). The gateway is not in R4's scope, so nothing was changed.
`tests/probes/test_stop_probes.py` tolerates exactly this one message for `timeout_zombie` and
nothing else.

## After the fix (6 Dec 2026, R2b, D00-68)
The invariant for `timeout_zombie` is restated: a call whose client gave up either has no effect at
all, or is fully recorded before any later stop returns; nothing commits after a hold, quarantine,
freeze or halt returns. What changed in the probe, and why: the check "a call the client gave up on
does not commit later" is gone, because the fix lets a call that was already forwarded finish and be
recorded after its client left (the alternative, dropping a payout the effect server accepted, was
rejected). Kept and strict: nothing commits after the halt returns; ledger, store and outbox agree
(including no outbox item without an `effect_submit`); every `tool_call` has a `tool_result`. Added:
the client retries each payout it gave up on under the same idempotency key, and no key may have
more than one `effect_submit`. The fix is in `rippleback/gateway/pipeline.py` (a call that changes
something runs as one shielded task under the commit lock; a stop takes the same lock, so it waits
for the call) and `rippleback/repair/unrecorded.py` (the release refuses, and alerts on, an outbox
item with no `effect_submit`). Results, 500 probes each, 125 per class, 0 violations in all four
classes: seed 20261204 (`docs/stop_probes_500_fixed_s1.json`) and seed 20261206
(`docs/stop_probes_500_fixed_s2.json`). `--mutant` on 40 probes still finds violations
(`commits after the halt`). The probes run in one process on the simulation `World` with the real
`GatewayCore`, store and outbox; they do not exercise an HTTP disconnect, and store writes lost in a
crash between the store commit and the ledger append remain a documented limit.

## Can the probes fail?

The probes had to be shown able to find a leak. With `--mutant` every containment operation
acknowledges and enforces nothing, the failure SOUNDGATE found in six frameworks. On 40 probes
(`docs/stop_probes_mutant_40.json`): `sibling_leak` 22 violations in 10 of 10 probes (payouts
accepted after a freeze, effects released while stopped, commits after a halt, a task started
during a halt); `timeout_zombie` 7 in 7 of 10. `replay_double_execution` and
`cancellation_orphan` found none under this mutant: they check exactly-once execution and
rollback, which a missing stop does not break, and no mutant for them was written. Their ability to
fail rests on their final-state checks, which are exercised only by the correct system passing.

## What the probes do not show

- Nothing about the Docker stack or a real network. Containment over HTTP, a gateway restart
  mid-stop (fence and containment state are not persisted across a restart, R2a) and bypass
  traffic are not probed.
- Scripted agents. An LLM agent that reacts to `RB_HELD` differently is not modelled.
- Time. The hold windows are driven by the injected clock, not by waiting.
- Zero violations in three classes is a result for these probes and 125 draws each. With 125
  probes and none failing, the 95% upper bound on a per-probe failure rate is 2.4%.
