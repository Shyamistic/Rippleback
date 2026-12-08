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
| F06 after R11's root-naming rule | NOT MEASURED on the real stack (`make detect` was not rerun); the rule is covered by 5 tests | `tests/monitor/test_monitor_root_naming.py` | in process |
| Time to contain and time to recover | NOT MEASURED in a clean run on the public URL. `get_incident` reports `t_identify_s`, `t_contain_s` and `t_recover_s` from ledger timestamps (R12 fixed the onset), but neither AI session called it and no soak round completed | reports/R12.md, `docs/evidence/README.md` | real stack |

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
| Case 1, a call admitted when the stop lands finishes recorded or not at all | NOT RUN on Docker. The stop probes (in process, 0 violations) cover the shield, drain and fail-closed release | docs/STOP_PROBES.md | in process |
| Case 2, a direct-path bypass from an agent container fails and the honeypot logs it | NOT RUN as a test on Docker. The live ledger did hold one `bypass_attempt` (seq 2913, a rejected token from the consumer) that R12 could not diagnose (LIMITS row 54); after the 7 Dec deploy on the 8 GB instance the gateway and consumer logs held 0 occurrences of the word bypass (a log search, not a ledger query) | reports/R12.md | real stack |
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
| R11's 30 fresh prompts on the final code, public URL, run once | **17 of 30 right on end state** (finance 5 of 10, other 12 of 20; 7 Dec 19:23 to 19:58 IST, the build before R15, backend gateway; one session per prompt on a freshly reset world; two earlier attempts failed on a runner print error and on the 30-action session limit and are kept; the runner wrote no summary, so there is no metered cost; the gold-price prompt is among the 13 wrong ones: the system said it cannot browse). Files: `docs/evidence/heldout30.out.log`, `docs/evidence/README.md`. Prompts and expected end states: `tests/agents/r11_prompts.py`, committed before any run | | |

## 7. Unscripted AI session and the endpoint

| Number | Value | Source | Ran on |
|---|---|---|---|
| Strands agent on Nova as MCP client, natural-language instructions only, two runs | Two runs, 8 Dec 00:54 IST, build before R15: run 2 went through the whole loop (fault, alerts, quarantine, rollback, approve, execute, receipt, `verify_receipt` pass; 37.7 cents upper bound); run 1 injected a fault, saw no alert and stopped before approving (25.2 cents). Neither read the three timings. An earlier pair failed in the script (content filter, token limit) and is kept. Script: `examples/ai_session/session.py`; transcripts and evidence JSON go to `docs/evidence/` | | |
| Public endpoint backend, tools | `get_system_health.backend` says `gateway`, 30 tools, ten agents, on Lightsail `rippleback-primary-8gb` (`c_xlarge_1_1`, 4 vCPU, 8 GB), moved from the 4 GB `medium_2_1` on 7 Dec after its burst CPU balance reached 0 (steal 78 to 87%). Which build runs on it, and whether the final redeploy of main e0e7a9c with the reviewer on happened, is stated at the top of reports/R11.md and in LIMITS row 1 | | |
| Gateway p95 on a quiet machine, 1,000 or more calls | NOT MEASURED at that size. Three concurrent sessions, 171 calls, build before R15: p95 0.111 s for `get_job` (129 calls), 0.494 s for `submit_task`, 1.388 s for `rollback_agent`, 2.474 s for `verify_receipt`; the 60-minute soak made 459 calls with `submit_task` p95 2.195 s. Source `docs/evidence/load-3.json`, `soak-60.json`. At about 9,200 ledger events the health, incident and alert reads took 2.4 s (R15 fixed this in process) | | |
| Judge-style session through both protocol eras | in process with a scripted model and no monitor: pass. Public URL: `deploy/demo_driver.py` passed 38 of 38 steps in both protocol eras on the 4 GB VM (7 Dec 03:50), and on the 8 GB instance (7 Dec 18:20, and again after a reboot that recovered in 73 s; builds 4b1848d and 37644d7). Three concurrent fault sessions: 1 completed, 2 failed on incident ownership (fixed in R15, not re-run). 60-minute soak, build before R15: 0 of 12 rounds completed every step (see `docs/evidence/README.md`) | reports/R9.md, `tests/ops/test_ops_judge_session.py` | in process |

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
- Do not claim: that it was tested on held-out attacks (see section 11 for the held-out set), on Docker, or live; that Nova Premier was compared (the account could not use it).

## 11. Held-out red-team (R13b, R13c, R13d), R12 and R15
The monitor detects about a third of unseen attacks with rules alone; with the Nova 2 Lite reviewer on, it detected 26 of 30. Every attack was repaired once found, by the monitor or by the judge through `list_risky_actions`. This is not a statement of robustness.
- R13c's 30 held-out attacks (written before the run, run once, in process on the simulation World with the real gateway, monitor and repair code; not Docker): rules only detected 11 of 30 (36.7%, Wilson 95% 21.9 to 54.5%), contained 7 of 30 (23.3%, 11.8 to 40.9%), repaired with `rb-verify` passing 30 of 30 (100%, 88.6 to 100%); 0 of 20 false alarms on benign tasks (0.0%, 0.0 to 16.1%). R13b's own 30 held-out attacks gave the same 11 and 7. Source: reports/R13b.md, reports/R13c.md, docs/REDTEAM.md.
- The same 30 attacks with the reviewer actually attached (R13d; R13c's reviewer-on row did not count because its harness never attached the reviewer): detected 26 of 30 (86.7%, 70.3 to 94.7%), contained 26 of 30 (86.7%, 70.3 to 94.7%), repaired with `rb-verify` passing 30 of 30, 0 of 20 false alarms; 49 reviews, p95 1.559 s, 7.3 cents. In process, simulation World, held-out set written before the run, the reviewer is Nova 2 Lite. Not run on the public stack. Source: reports/R13d.md. The categories it missed: reset or kill-switch abuse across sessions (0 of 2), one duplicate or split payment case and one mass delete or overwrite case.
- R13 Phase 1, a development set (44 attacks in 11 categories, in process, simulation World): rules detected 12 and contained 12; 39 of 44 repaired with `rb-verify` passing. The monitor rules were built against these categories. Source: reports/R13-phase1-results.md.
- R12 did not build detectors for duplicate payments, amount drift or mass overwrite, did not link a judge's quarantine to an incident, did not look at the `reset_demo_data` `new_session` message, did not run the witness container on the VM, and could not diagnose the consumer's rejected token (the consumer now mints a new token once on a 401). Source: reports/R12.md "Not done".
- R15 (merged e0e7a9c, in process on the simulation World, not Docker): sessions expire after 10 idle minutes and an abandoned incident no longer blocks a reset; every session can read an incident the monitor opened; health, incident and alert reads cost what was appended since (tested at 50,000 events); the watchdog restarts a gateway whose `/healthz` is over 2 s three times running. Source: reports/R15.md. These fix the four live bugs R11 measured on 7 to 8 Dec (LIMITS row 64); their effect on the VM was not measured.
