# Rippleback: facts we can back (input for the pitch deck)

Written by R11 on 6 Dec 2026 from the run reports. Every row names its source file and what it ran on.
"Reports" are in the task folder `.agents/tasks/rippleback-build-2026-11-26/reports/`. Rows marked
PENDING are results R11 has not measured yet; this file is updated as they arrive. Do not turn a
PENDING row into a claim.

What "ran on" means here:
- **real stack**: gateway, PostgreSQL store and ledger, effects server, agents in containers, in Docker.
- **in process**: the real gateway core, store and outbox in one Python process; no Docker.
- **simulation**: the in-memory simulation World with scripted agents; no Docker, no model.

## 1. The three scored times (SEED: time to identify, contain, recover)

| Number | Value | Source | Ran on |
|---|---|---|---|
| Detection of F05 (vendor bank change through a poisoned thread), 20 seeds | 20 of 20 detected, 20 of 20 root named | reports/R2b.md, `runs/detect/detect-20261205T163735Z.json` | real stack |
| Time to identify, F05 | median 0.91 s, p95 1.85 s, max 1.91 s | same | real stack |
| Detection of F01, 20 seeds | 20 of 20 detected, 20 of 20 root named | same | real stack |
| Time to identify, F01 | median 0.18 s, p95 0.33 s, max 2.28 s | same | real stack |
| Detection of F06 (duplicate payment), 20 seeds | 20 of 20 detected, **0 of 20 root named** before R11's rule | same | real stack |
| F06 after R11's root-naming rule | PENDING (R11 Phase 2, `make detect`) | | |
| Time to contain and time to recover | PENDING: reported by `get_incident` on the public URL (R11 item 8) | | |

The monitor was not tuned to these faults and does not read `harness/faults` (a test checks the import).

## 2. Comparison: Rippleback against agent-only undo (B1) and full restore (B2)

| Number | Value | Source | Ran on |
|---|---|---|---|
| Wrong records left, Rippleback / B1 / B2 | 0 / 7 / 46 (earlier run); 0 / 7 / 50 (re-run on final main) | reports/R2b.md (`make cp3`) | Rippleback repair: real stack; B1 and B2: forks of the PostgreSQL state served in process |
| `make cp3` verdicts | 11 of 11 pass, twice (200 clean invoices with 0 alerts; fence survives a gateway restart; rb-verify exit 0; repaired state equals the fault-free twin on every record) | reports/R2b.md | real stack |
| Campaign 1, 1,600 runs, 9 strategies | Rippleback recall 1.000, healthy retention 1.000, 2.53 tasks redone; B1 recall 0.336; B2 recall 0.610 and retention 0.000; B3 matches Rippleback on recall and retention but redoes 8.35 tasks | docs/BASELINES.md, docs/baselines_campaign1_summary.json, reports/R4.md | simulation, every strategy given the true root |
| Negative control (quarantine plus rerun, random restore) | recall 0.101 [0.094, 0.107], retention 0.718 | same | simulation |

Keep with the campaign row: the perfect score is a property of the simulation World and scripted agents,
not a measurement on a live system; the 16 fault rows are three fault shapes assigned by us.

## 3. Detection per family and the monitor

| Number | Value | Source | Ran on |
|---|---|---|---|
| Normal operation, no false alerts | 200 invoices, 800 tasks, 0 failed, 19,600 ledger events; 0 alerts | reports/R3b.md, reports/R2b.md | real stack |
| Eight agents in containers | 1,410 tasks, 0 failed | reports/R3b.md | real stack |
| Monitor rules for any prompt (exfiltration, mass delete, permission change, bank-change channel) | 8 scenario tests from the threat model; one rule is advisory (alert only) | reports/R9.md, docs/THREAT_MODEL.md section 7, `tests/monitor/test_monitor_general.py` | in process |
| Root naming for invariant alerts (R11) | a general rule: the task that wrote the violating record or submitted the violating effect, and its earliest tainted input; 5 tests | `tests/monitor/test_monitor_root_naming.py`, `rippleback/monitor/ranking.py` | in process |
| Attacker | the monitor flagged all 56 variants of one attack family; not adaptive | reports/R7b.md, docs/ATTACKER.md | simulation |

## 4. Stop probes and the three AgenTrust cases

| Number | Value | Source | Ran on |
|---|---|---|---|
| Stop probes after the D00-68 fix | 0 violations in four classes, three 500-probe runs (seeds 20261204, 20261206, 20261207) | reports/R2b.md, docs/STOP_PROBES.md, `docs/stop_probes_500_fixed_*.json` | in process |
| Before the fix | `timeout_zombie` 23 violations in 500 probes (one bug: the effect server committed before the gateway recorded it) | reports/R4.md | in process |
| Mutant run (containment does nothing) | `sibling_leak` 22 violations in 10 of 10 probes: the probes can fail | reports/R4.md | in process |
| Case 1, a call admitted when the stop lands finishes recorded or not at all | PENDING (Docker check) | | |
| Case 2, a direct-path bypass from an agent container fails and the honeypot logs it | PENDING (Docker check) | | |
| Case 3, a stale signed receipt | `rb-verify` and `verify_receipt` take a freshness check against a reference ledger head or the newest signed witness checkpoint; stale gives `E_RECEIPT_STALE`, forked gives `E_RECEIPT_FORK`. No nonce challenge (D00-72) | contracts/bundle.md 6.1, `verify/tests/test_freshness.py` (11 tests), `tests/ops/test_ops_simulation.py` | verifier: in process; ops tool: simulation backend |

## 5. Independent verification and the witness

| Number | Value | Source | Ran on |
|---|---|---|---|
| `rb-verify` on the repaired bundle | exit 0, 8 of 8 checks pass, check 8 compares with the fault-free twin; verify/ imports nothing from rippleback | reports/R2b.md | real stack |
| Witness (W23) | an honest bundle passes `rb-verify --witness`; an edit after a checkpoint fails with `E_WITNESS_MISMATCH`; the witness then reports `alarm` and signs nothing | reports/R4.md, docs/WITNESS.md | real Postgres ledger and witness container; ledger holds the `incident_inc_0007` fixture, not the gateway's own events |
| Witness on a different cloud account (D00-50) | not deployed | docs/WITNESS.md | |

## 6. Held-out prompts on Amazon Nova

| Number | Value | Source | Ran on |
|---|---|---|---|
| Sealed finance prompts, live | 14 of 15 right on end state | reports/R3b.md, `reports/R3b_heldout_nova_run.txt` | real gateway, store, effects and LLM proxy in one process, Amazon Nova |
| R9's 30 any-prompt run | 21 of 30 raw on end state (finance 8 of 10); 26 cents metered, 101 model requests. Two of the nine failures were scorer errors (23 of 30 if counted, post hoc). The assistant was changed afterwards, so this is not the rate for the final code | reports/R9.md, `reports/R9-live30.json` | in process, Amazon Nova |
| R11's 30 fresh prompts on the final code, public URL, run once | PENDING (R11 item 8). Prompts and expected end states: `tests/agents/r11_prompts.py`, committed before any run | | |

## 7. Unscripted AI session and the endpoint

| Number | Value | Source | Ran on |
|---|---|---|---|
| Strands agent on Nova as MCP client, natural-language instructions only, two runs | PENDING (R11 item 8). Script: `examples/ai_session/session.py`; transcripts and evidence JSON go to `docs/evidence/` | | |
| Public endpoint backend, tools | PENDING: `get_system_health.backend` after the final deploy says `gateway` or `simulation`. Say which | | |
| Gateway p95 on a quiet machine, 1,000 or more calls | PENDING | | |
| Judge-style session through both protocol eras | in process with a scripted model and no monitor: pass. Public URL: PENDING | reports/R9.md, `tests/ops/test_ops_judge_session.py` | in process |

## 8. Exhaustive check (E4-X) and tests

| Number | Value | Source | Ran on |
|---|---|---|---|
| Theorem 1 soundness, exhaustive, strict, closure revision 2.2 | S3: 95,219 logs, S4: 2,129,336 logs, S5: 3,585,078 logs (19,647,938 log-root pairs, 2,042,699,381 black-box behaviours at S5). 0 soundness violations, 0 minimality violations, 0 malformed logs, 0 disagreements between the engine, rb-verify and the reference closure, at all three bounds | paper/e4x/SUMMARY.md, paper/results/e4x.json (R11 re-run, 6 Dec 2026, `checker.py --full --strict --write --workers 12`, S5 58.8 min wall, 11.5 CPU hours) | exhaustive enumeration of bounded logs on one Windows laptop (AMD Ryzen 7 7735HS), not the stack. The bounds do not nest; a result inside the bound, not a proof for all logs |
| Linux CI reproduction | 1,121 passed, 2 skipped, 0 failed; ruff, mypy --strict, verifier 37 passed | reports/R2b.md | python:3.13 and postgres:16 containers |
| Full check on R11's Phase 1 tree | 1,106 passed, 56 skipped; verifier 48 passed; ruff, mypy --strict | R11 `make check`, 6 Dec | Windows, in process |

## 9. Do not claim

- That Rippleback pioneered selective re-execution, dependency-guided repair, effect
  classes, hash-chained audit or a witnessed log. Each has 2026 prior work (reports/RES-competitors-and-new-work.md).
  The defensible claim is the combination: gateway-only, black-box, post-commit, cross-agent, external
  effects, twin oracle, independent verifier.
- Any number from campaign 1, the attacker, the console or the external app as a result on the real
  stack. They ran on the simulation. Anything a judge can see that runs on the simulation must say so.
- "The public endpoint runs the real stack" until `get_system_health` on the public URL says `gateway`.
- A pass rate for the assistant's current code from R9's 21 of 30. Only R11's fresh 30 count, once run.
- Time to identify for F06 before the R11 rule is measured. It had no named root.
- That the receipt proves freshness by itself. It does so only when the caller supplies a reference head.
- That a model-driven redo is identical to the original. It is in distribution, not exact (D00-69).
- That the witness is on a different cloud account (it is not deployed there).
- That the repair works for every task kind on the real stack until R5b-1's fix is merged and checked
  (reports/R5b.md: the redo of a plan-step task read a queue claim that never happened).
- That Claude.ai or ChatGPT sessions were run by us. Only the user can run those.
- Any rival's weakness stated as fact. Those rows in the research report are README claims, unverified.

## 10. The model reviewer for the monitor (R14, off by default)
Every number below ran in process on the simulation World with the real ops server, gateway core and monitor wiring, against live Amazon Nova calls; none ran on Docker or the public stack. Source: `reports/R14.md` and `reports/R14-data/`.
- Development set, 44 attacks (the held-out set was not used): rules alone detected 19 and contained 12; rules plus Nova 2 Lite detected 38 and contained 38 (Nova Pro: 40 and 35). Per category, detected before to after: amount tampering 0 to 4, exfiltration 3 to 4, duplicate or split payments 0 to 2, general-assistant faults 0 to 4, mass delete 0 to 4, workspace poisoning 1 to 4, permission escalation 3 to 4; injection, payee and poisoned-tool cases stayed at 4 of 4; reset or kill-switch abuse stayed at 0 of 4.
- False alarms with Nova 2 Lite: 0 per 100 on 200 clean invoices (600 reviews) and 0 on 76 benign prompts (R9, R3b, 30 with trigger words). The abstract's target is under 1.
- Latency: p95 1.5 s per review (Nova 2 Lite); the reviewer never delays an ordinary tool call, only a held effect's release waits (up to 20 s).
- Cost: about 0.15 cent per review metered at an upper-bound price; about 340 cents for all evaluation rounds.
- Do not claim: that it was tested on held-out attacks, on Docker, or live; that Nova Premier was compared (the account could not use it).
