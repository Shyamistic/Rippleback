# Rippleback: SEED checkpoint, 2 Dec 2026
> This is the 2 Dec checkpoint, kept as written. The final submission and the current state are in
> [SUBMISSION.md](SUBMISSION.md), and judges start at [docs/JUDGE_GUIDE.md](docs/JUDGE_GUIDE.md).

Team Ship of Theseus (Shyam Sharma, Agnibha Paul), sub-theme The Kill Switch. State of main
on 1 Dec 2026, about 23:45 IST. Every number below names its source; "simulation" means the real engine code on a
simulated world with scripted agents, not the real gateway, a database, containers or a model.

**Rippleback** is a gateway that records what every agent in a network read and changed, so that when
one agent goes wrong it can repair exactly the damage that spread from it, leave healthy work alone,
and produce a receipt a separate program checks.

## What is built

- **The engines, tested.** The damage-set engine, the fence, the repair planner and executor, the signed
  receipt, and `rb-verify`, a separate verifier that does not import our code. `make check` passes:
  **901 passed, 30 skipped** (29 need PostgreSQL, 1 is an opt-in latency test), ruff and `mypy --strict`
  clean (`.\make.ps1 check`, 1 Dec).
- **The gateway, store, ledger, monitor, effect outbox, LLM proxy and fault harness**, each with its
  own tests (gateway 144, store 42, ledger 11, monitor 60, effects 37, llmproxy 76, agents 22, harness 122;
  `pytest tests\<folder> --collect-only`). They are not yet joined into one running stack.
- **An eight-agent network** (orchestrator, inbox, vendor-master, matcher, approver, payments, reconciler, reporter) with a sealed-prompt consumer and three modes (scripted, l1, l2), tested in one process against the real gateway with a fake model.
- **A public MCP endpoint** that runs the Kill Switch loop on the simulation.

## What is live on the endpoint

`https://rippleback-35-154-156-136.sslip.io/mcp`: no key or login, Streamable HTTP, both MCP protocol
eras, **20 of the 29 designed tools** ([docs/TOOLS.md](docs/TOOLS.md), checked against the server by a
test). It is a **simulation** and says so in `get_system_health` and every tool description. It runs
the loop `reset_demo_data`, `rollback_agent`, `get_damage_graph`, `approve_repair`, `execute_repair`,
`get_receipt`, `verify_receipt`, and the agent-only comparison. Not served: submitting tasks, the
red-team tools, strategy comparison on forks. What is real and what is not, tool by tool:
[docs/LIMITS.md](docs/LIMITS.md).

## Try it in five minutes

1. Connect: [docs/CONNECT.md](docs/CONNECT.md) (MCP Inspector, Claude, ChatGPT, Python SDK).
2. Run the loop in the table of CONNECT.md section 6: roll back `vendor-master`, approve, execute,
   read the receipt, run `verify_receipt`, then reset and run the same fault with `mode: agent_only`.
3. Read what the receipt proves: [docs/SAMPLE_RECEIPT.md](docs/SAMPLE_RECEIPT.md) (a real receipt from
   the simulation, with `rb-verify` re-runnable on the checked-in bundle). Trust boundaries and what we
   do and do not guarantee: [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md).

## Numbers we can back

| Number | What it is | Source |
|---|---|---|
| 17 objects, 7 records restored, 2 refunds, 1 payout cancelled, 6 tasks redone, 0 open items | The simulated cascade (a bad bank-account change, three payments, three bookings) repaired | [docs/SAMPLE_RECEIPT.md](docs/SAMPLE_RECEIPT.md); the loop run on 1 Dec in both protocol eras |
| 17 clean record versions, same Merkle root before and after | Repair left unaffected records byte-identical | receipt check 4, same sample |
| 8 of 8 checks pass | The independent verifier on that receipt; it fails on a wrong key (exit 1) and on a changed byte (exit 2) | `rb-verify docs\sample\bundle.zip ...` (command in the sample doc) |
| 4 wrong records left | Agent-only undo of the same fault. The damage-set repair ends with 0 differences from the fault-free run (check 8) | `rollback_agent` with `mode: agent_only` and the sample receipt, run on 1 Dec |
| 0 soundness violations, 0 minimality gaps | Exhaustive check of the damage-set rule on every log of 3 events (95,219 logs, 177,148,945 behaviours) and 4 events (2,129,336 logs, 653,047,115 behaviours); a quick version (12,910 logs) runs in every `make check` | `paper/e4x/SUMMARY.md`; `reports\V03.md` |
| 1,000 trials, 0 tainted commits | The fence under concurrent reads and effects (fake store) | `tests/contain/test_contain_trials.py` |
| +3.2 ms median, +4.0 ms p95 per read through the gateway | Added latency, loopback, in-memory ledger, no containers, Windows, 1,000 calls per path | `RB_LATENCY_TEST=1 pytest tests\gateway\test_gateway_latency.py -s`, run 1 Dec |
| 6 hold windows, observed = predicted | Tainted payouts released at each window equal the count of delays above it, inside the 95% interval; delays drawn from an exponential, not measured | `python -m rippleback.repair.hold_sweep --n 200 --seed 1`, run 1 Dec; `reports\R3a.md` |
| 16 fault families, 1,600 episodes in 106 s, repair recall 1.000 | Simulation, **given the true root**. This is not detection | `reports\W17.md` |
| 11 of 11 Docker checks, 61 proxy tests at the time | LLM proxy: no provider key reachable from an agent container, cap 0 refuses, byte-identical cache; fake provider only | `reports\R3a.md` |
| 18 of 20 prompts `done`, 2 `cannot_do`; 24 invoices through six agents, 0 failed tasks, 5 of 5 invariants | The eight-agent network on the real gateway in one process, fake provider (not a model) | `NOTES.md` (W16), `tests/agents` |
| 20 tools, 3 client modes, 2 SDK generations | `tools/list` through the Inspector CLI (default, legacy, modern) and Python SDK 2.3.0 and 1.30.0 on the public URL | [docs/CONNECT.md](docs/CONNECT.md), run 1 Dec |
| 16 of 16 checks, both eras | The full loop on the public URL by R5a | `reports\R5a.md` |

Not claimed: detection speed, false-alarm rate, containment time and healthy-work retention on the real
stack have not been measured. The abstract's targets for them stay targets. A language model has run in
the system only once, in a smoke test in one process: Amazon Nova 2 Lite planned 5 sealed prompts
through the LLM proxy, all 5 as expected after the plan check was adjusted on those same prompts (4 of 5
failed before the change), for about US$0.04 (`NOTES.md`, W16). A check on fresh prompts is pending.

## What comes next

| Step | What it fixes | When |
|---|---|---|
| Merge the real-stack parts in progress (R2a: PostgreSQL ledger, agent containers; R2s: store restore, repair role) | The gateway's ledger and the repair path are in memory today | this week |
| R2b: monitor in the gateway, repair on the real stack, `make cp3`, detection of three fault families, executed agent-only and full-rollback baselines | The core proof has never run end to end | before the 6 Dec freeze if it lands; otherwise the endpoint stays a simulation |
| The model on 15 fresh sealed prompts, scored on the end state, and the eight agents in containers on the real stack | The model has only run a 5-prompt smoke test it was tuned on | 2 Dec |
| R5b: the other 9 tools and the real versions of the 20; sessions in Claude and ChatGPT | Judges can submit tasks and inject faults | after R2a and R2b |
| Held-out fault families by Agnibha | The abstract's independent fault author | by the dress rehearsal |

## Dates

SEED: prototyping 25 Nov to 2 Dec, mentorship 3 to 7 Dec, finale 9 Dec (SEED's site text, kept in
`seed_reference_texts.txt`). Ours: this checkpoint 2 Dec; mentor call 3 or 4 Dec, to be booked when
SEED's link arrives; code freeze 6 Dec 18:00; dress rehearsal 8 Dec (`reports\AUDIT-A-build-and-demo.md`
section 2.4, `SEED2026_plan.md`). These are plans, and the audit notes that if R2b slips past 3 Dec the
simulation is what judges will see on 9 Dec.

## Update, 7 Dec 2026: what is live
The text above is the 2 Dec checkpoint, kept as written. Since then the public endpoint
(`https://rippleback-35-154-156-136.sslip.io/mcp`) was switched from the simulation to the real stack.
- **Live:** `RB_OPS_BACKEND=gateway` on the Lightsail VM `rippleback-primary` (4 GB, Ubuntu 24.04): the gateway,
  PostgreSQL ledger, monitor, effects server, ten agents in containers (approver, assistant, inbox, matcher, orchestrator, payments, reconciler, reconciler-reporter, reporter, vendor-master, from list_agents) in mode l1 on
  Amazon Nova through the LLM proxy (global cap 500 cents, 20 cents a task), a consumer container for sealed
  prompts and repair redo, a mock bank and mock mail. Source: `reports/R5b.md`, `get_system_health.backend`.
- **Checked on the public URL, both protocol eras, before and after a reboot:** `deploy/demo_driver.py`, 38 of 38
  steps (reset, sealed task, F05 through sealed prompts, alert, quarantine, damage graph, rollback, approval,
  repair, receipt, `rb-verify`, release). The VM needed about a minute to answer `/healthz` after the reboot.
- **How to use it:** the real-stack loop is in [docs/CONNECT.md](docs/CONNECT.md) section 6. Judges may reset the shared world freely with `reset_demo_data` (refused only while another session has work in flight).
- **Red-team Phase 1:** Red-team Phase 1 (R13, a development set, not a held-out result; run in process on the simulation World with the real gateway, monitor and repair code, not Docker): 44 attacks in 11 categories through the public tools. The monitor detected and contained 12 of 44. For 39 of 44 the repair finished and `rb-verify` passed, after the judge quarantined the agent in the cases the monitor missed. Source: `reports/R13-phase1-results.md`.
- **Update, 8 Dec:** the endpoint moved to an 8 GB instance (`c_xlarge_1_1`) after the 4 GB one ran out of burst CPU, and main was redeployed with the Nova 2 Lite reviewer on. Held-out red-team, in process: 11 of 30 attacks detected with rules only, 26 of 30 with the reviewer. Evidence of the public runs, failures included: [docs/evidence/README.md](docs/evidence/README.md). Demo video: <https://youtu.be/gRY_zQx-uoE>.
- **Not claimed:** the twin check is skipped on the real stack; the orchestrator's and the assistant's tasks are
  listed as not redone with a reason (D00-73); the bank and the mail are mocks; the ledger keeps every session
  since the gateway first started. See `docs/LIMITS.md` rows 1, 10, 33 and 44 to 47.