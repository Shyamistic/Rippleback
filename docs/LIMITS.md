# Limits: what is not done, or done only in simulation

State as of **1 Dec 2026**, this branch built on main `bf1ff3b`, `.\make.ps1 check` on it: **901 passed, 30 skipped**
(29 need PostgreSQL, 1 is an opt-in latency test), ruff, ruff format and `mypy --strict` clean, and the
quick exhaustive closure check with 0 soundness violations, 0 minimality gaps and 0 disagreements
(12,910 logs, 570,559 behaviours). Nothing in this file is planned work described as done. Each row says
which run closes it. "Not started" means the run has no commits.

## The runs named below

The names are the task folder's `ORCHESTRATION.md`. Status is from the git branches of 1 Dec 2026.

| Run | What it is | Status |
|---|---|---|
| R2a | The real stack, part 1: gateway writes to PostgreSQL, agent containers, effect server | In progress: branch `r2a-real-stack`, 5 commits, not merged |
| R2s | Store: PostgreSQL restore and as-of reads, repair-role check, fence on revision 2.2 | In progress: branch `r2s-store-repair`, 5 commits, not merged |
| R2b | The core proof: monitor in the policy chain, repair on the real stack, redo for containers, `make cp3`, detection of F01, F05, F06 over 20 seeds, executed B1 and B2, tag `cp3-core-proof` | Not started |
| R3b | Eight agents, three modes, sealed-prompt consumer, model access through the LLM proxy | Merged to main (commits 10e633b to f1ff3b); no live model call yet |
| R5b | The ops tools on the real stack: the other 9 tools, the real versions of the 20 | Not started |
| R4 | Baselines B3 to B7, 500 stop probes, off-gateway witness | Not started |
| R6 | Console v1 on a live data source | Not started |
| R7 | An unmodified external app, agent-to-agent messages, an adaptive attacker | R7a merged on 4 Dec: implicit tasks, an unmodified Strands app, A2A, all in process or on the simulation World. The Docker-stack run waits for R2b and is part of the orchestrator's integration pass. |
| R8 | Deck, 3-minute video script, Q&A | Not started |
| T02 | Rewrite of the typeset theory | Not started |
| P1 to P5 | Paper experiments with language-model agents | Not started |
| W17 | Fault harness v2 (16 simulated families) | Merged (`3432085`) |
| V03 | Closure revision 2.2 | Merged; the 5-event re-run is pending |

## 1. What a judge sees on the endpoint

| # | Limit | State today | Source | Closed by |
|---|---|---|---|---|
| 1 | The whole endpoint is a simulation. Twelve of the 20 served tools run four scripted agents behind an in-process stand-in for the gateway (three of those also touch the repair world); seven run only the repair loop on a simulated world; `get_job` has no world. | `get_system_health.backend` is `simulation`. No tool runs on the real gateway, a database, containers, the real monitor or a model. | `docs/TOOLS.md` (generated, tested), `tests/ops/test_ops_simulation.py` | R2b, then R5b |
| 2 | 9 of the 29 contract tools are not served: `compare_repair_strategies`, `get_boundary_events`, `list_fault_library`, `submit_task`, `upload_document`, `send_inbound_email`, `set_agent_config`, `register_tool`, `inject_fault`. | They are absent from `tools/list`, so an assistant never sees them. | `docs/TOOLS.md` | R2a and R5b (`submit_task`: the agents exist, the ops server cannot reach them), R2b and R5b (`compare_repair_strategies`, `get_boundary_events`, `set_agent_config`), R5b (the red-team tools) |
| 3 | Alerts come from a stand-in document scanner, not the monitor. | `get_alerts` says so in its description. | `rippleback/ops/server.py` (`SIMULATION_EXTRAS`) | R2b (monitor in the gateway) and R5b (an alerts route) |
| 4 | No judge can send their own document, email, fault or sealed prompt. | The tools for these are not served. A judge can read one seeded invoice that carries a hidden instruction, neutralised (`get_document`). | `docs/TOOLS.md` | R5b, R3b |
| 5 | One shared world. After one judge repairs the incident, the next `rollback_agent` for that agent changes nothing until someone calls `reset_demo_data`. | The result says so. Two people using the endpoint at once interfere. | `reports\R5a.md` | Not planned: a design choice (per-judge sessions are off, OPS-10) |
| 6 | Receipts and the incident stopwatch show simulated dates (2026-11-27) and "identified" equals "fenced". The operator names the root by calling `rollback_agent`; no monitor detected anything. | The identification and containment numbers on a receipt say nothing about real detection speed. | [SAMPLE_RECEIPT.md](SAMPLE_RECEIPT.md), `reports\R5a.md` | R2b |
| 7 | The gateway latency `get_system_health` reports (p50 3 to 4 ms in the runs of 1 Dec) is the stand-in's, not the real gateway's. | The real gateway's added latency was measured separately: see the paragraph after the table in section 2. | `get_system_health` output | R2b |
| 8 | State is in memory: a restart of the ops process restarts the demo from its seed and forgets jobs and idempotency keys. | By design for the simulation. | `rippleback/ops/jobs.py`, `deploy/README.md` | R5b (partly) |
| 9 | One Lightsail VM in one region and no live standby. A snapshot restores it: about 2 minutes to a healthy instance (29 Nov rehearsal). | The UptimeRobot monitor in `deploy/RUNBOOK.md` section 3 is created by hand; this run has no record that it exists. | `deploy/RUNBOOK.md` sections 3 and 5 | You (the monitor); no run for a standby |
| 10 | Caddy keeps no access log, so "no 401, 403, 421 or 5xx" rests on client results and the ops log. | Confirmed absent by R5a. | `reports\R5a.md` | R5b |
| 11 | No session has been run from Claude or ChatGPT. Inspector CLI and two SDK generations connect in both protocol eras. | See [CONNECT.md](CONNECT.md). | `reports\W28.md` | R5b (acceptance with both assistants); you (accounts) |

## 2. The core system

| # | Limit | State today | Source | Closed by |
|---|---|---|---|---|
| 12 | The gateway's ledger is in memory, so events do not survive a restart. | `rippleback/gateway/app.py` falls back to the in-memory ledger. The PostgreSQL writer exists; 6 ledger and 23 store tests that need a database are skipped without one. Wiring is on the R2a branch. | `reports\AUDIT-A-build-and-demo.md` A1, `git log main..r2a-real-stack` | R2a |
| 13 | The monitor is in no running process. Detection of F01, F05 and F06 has never run. The one false-alarm figure is 0 alarms in two 200-invoice runs (800 scripted tasks each) on a fake gateway with reference data the workload itself supplied. | The monitor has 60 unit tests. | `reports\REPORT_W14.md` | R2b |
| 14 | Repair is not attached to the real stack. Redo replays Python programs; a container has none, so redo of containerised agents needs a protocol. Repair of the simulation is real code on a simulated world. | `RepairService` is attached only to the simulation host. | `reports\R1-report.md`, `reports\AUDIT-A-build-and-demo.md` | R2b (with R2s for store restore) |
| 15 | PostgreSQL restore, as-of reads, a repair-role check and fence exclusion for already-claimed queue items are not on main. A repair-role check and revision 2.2 in the fence are on the R2s branch. | A tainted `queue.claim` already handed out is not recalled when the fence refuses it. | `git log main..r2s-store-repair` | R2s |
| 16 | Containment and fence state live in memory and are lost when the gateway restarts. | The fence proof used a direct-call fake store: 1,000 trials, 0 tainted commits. | `tests/contain/test_contain_trials.py`, `reports\AUDIT-A-build-and-demo.md` | R2b |
| 17 | The outbox release gate and per-class hold windows are wired only in the simulation; nothing sets `RB_HOLD_WINDOWS` in compose. Window sizes need the measured delay distribution. | The hold sweep reproduces the predicted released count at 6 windows, with the delay drawn from an exponential, not measured. | `python -m rippleback.repair.hold_sweep --n 200 --seed 1` (run 1 Dec), `reports\R3a.md` | R2b, and the experiments for real delays |
| 18 | The off-gateway witness does not exist. The witness in a receipt is the simulation's own key, so check 1 shows the log was not changed after the checkpoint, not that a separate party saw it. The live health reads `witness: unreachable`. | `rb-verify` checks witness signatures against a pinned key. | `reports\AUDIT-A-build-and-demo.md` A1 | R4 |
| 19 | Bypass attempts that Docker drops are not logged. An agent container is a `sleep` stub on main. | A bypass that reaches the gateway is logged (`bypass_attempt`). The boundary checks pass in Docker on the rehearsal stack and on the W03 stack. | `deploy/README.md`, R2a branch | R2a, R2b (logged honeypot) |
| 20 | The LLM proxy has never called a real model. It is tested on a fake provider and on Bedrock-shaped fixtures built from documentation (a Converse adapter for Amazon Nova 2 Lite and Nova Lite, and the older gpt-oss adapter), not recorded. The AWS account cannot use `openai.gpt-oss-20b`, so the planned finale model is Nova 2 Lite with a scripted fallback; its ap-south-1 prices are unverified and metered at an upper bound. Agents now report what the gateway delivered to them, but that is the agent's own account; the gateway's report is not wired. | 61 proxy tests and 11 of 11 Docker checks at R3a (76 proxy tests now) with the fake provider (R3a); the Converse adapter and payload reports are tested in `tests/llmproxy` and `tests/agents`. Spend cap 0. | `reports\R3a.md`, `NOTES.md` (W16) | R2b (gateway-side payload reports), you (Bedrock access and a key), then a live smoke test |
| 21 | The eight agents (orchestrator, inbox, vendor-master, matcher, approver, payments, reconciler, reporter) exist in three modes (scripted, l1 with the model on the orchestrator and document reading, l2 with every agent model-driven) with a scripted fallback. They run only in tests: one process, the real gateway, store and proxy over loopback, a fake provider; not in containers. l2 is exercised on one role. | In tests, a 24-invoice flow through six agents has 0 failed tasks and passes all 5 invariants. No agent has run against a real model. | `NOTES.md` (W16), `tests/agents` | R2a (containers), R2b |
| 22 | Sealed prompts: the consumer exists and 20 sample prompts end `done` (18) or `cannot_do` (2) in tests with a fake provider. The prompt format is unknown (SEED has not said) and how SEED's red team injects faults is unknown. The ops server has no route to the consumer, so `submit_task` is not served. | A question for SEED is in `reports\SEED-email-draft.md`. | `NOTES.md` (W16), `reports\AUDIT-A-build-and-demo.md` | R5b, and SEED's answer |
| 23 | The clean-lane contract is open: records a clean lane writes while repair runs are left out of both clean sets, which `contracts/bundle.md` section 4 does not allow. | Needs a decision by the contract owner. | `reports\R1-report.md` | R2b |
| 24 | The ops server's real-gateway adapter (`RB_OPS_BACKEND=gateway`) has never been deployed. It lists a tool only if its route answers. | 12 tools at most, tested against mocks and in process. | `reports\W29-report.md` | R2b, R5b |

Gateway cost, measured on 1 Dec with the opt-in test (`$env:RB_LATENCY_TEST='1'; pytest
tests\gateway\test_gateway_latency.py -s`): loopback, the store and the gateway in separate processes,
SDK 2.3.0, 1,000 calls per path, in-memory ledger. A read through the gateway adds **3.2 ms at the
median and 4.0 ms at p95** (4.5 ms paired); a write adds **3.4 ms and 4.4 ms** (4.9 ms paired). The
gateway's own time is 0.6 ms at the median and 0.9 ms at p95. This is Windows, one machine, no
PostgreSQL, no containers and no network. The abstract has no latency target.

## 3. Faults, baselines and the abstract's other promises

| # | Limit | State today | Source | Closed by |
|---|---|---|---|---|
| 25 | The 16 fault families exist only as simulation injectors. The campaign of 1,600 simulation episodes in 106 s reports repair recall 1.000 and healthy retention 1.000 for every family, **given the true root**. That is not detection recall. | The campaign never ran a detector, a container or a real bank. | `reports\W17.md` | R2b (detection on the real stack), W17's Docker forms after R2a |
| 26 | The abstract promises faults "written by a teammate who did not build the monitor". The 16 families were written by a coding agent (`W17, GPT-5.6 Luna coding agent` in the manifest). No held-out family exists: the loader is built and tested with a sample outside the repository. | The promise is not met. | `reports\W17.md`, `docs/heldout_faults.md` | You and Agnibha (the fault families and the held-out set) |
| 27 | Baselines B1 (agent-only undo) and B2 (snapshot restore) exist. B3 to B7 do not. The three-way comparison on forked copies, with B1 and B2 executed, does not exist; today `mode: agent_only` shows B1's result in the simulation (4 wrong records left). | B1 is also shown by `rollback_agent` with `mode: agent_only`. | `baselines/`, [CONNECT.md](CONNECT.md) | R2b (B1, B2 executed on forks), R4 (B3 to B7) |
| 28 | 500 stop probes and the head-hash witness test are not built. | Only the fence race test exists. | `reports\AUDIT-A-build-and-demo.md` R4 | R4 |
| 29 | **Partly closed (4 Dec).** Implicit-task mode exists (`tools.md` 1.1, D00-63). An unmodified Strands Agents app (`strands-agents==1.69.0`) ran through the gateway with only its MCP server entry changed, a poisoned document made it change a vendor account and pay, and repair plus `rb-verify` passed. That run used the **simulation World** for the store, outbox and bank, not the Docker stack, and the Docker run is pending R2b. Rippleback cannot re-run the app: its task is `not_redone`, tasks that read its output are open items, and the receipt lists the app's own model calls and internal state as unmediated. See `docs/EXTERNAL_APP.md`. | The abstract's claim is worded as what that demo shows. | `reports\AUDIT-A-build-and-demo.md` R7 | R7 (and a decision) |
| 30 | Agent-to-agent messaging beyond the mediated `msg.send`, and an adaptive attacker, are not built. | The abstract promises only that agent messages pass through one gateway. | `reports\AUDIT-A-build-and-demo.md` R7 | R7 |
| 31 | The console is v0 on a recorded fixture. Nothing serves its API from a live gateway. | 3 tests (W15's report; not part of `make check` and not run for this document). | `reports\W15-console-v0.md` | R6 |
| 32 | The abstract's targets (median identification under 10 s, containment within 5 s, fewer than 1 false alarm per 100 clean tasks) have not been measured on anything but a simulation or a fake. | Targets, not results. | `abstract_draft.txt` | R2b |

## 4. Proofs and the verifier

| # | Limit | State today | Source | Closed by |
|---|---|---|---|---|
| 33 | `paper/theory/theory.tex` does not compile, and as printed Theorem 1 is false on a one-event log (its closure lacks the base-version edge); its minimality proof predates revision 2.2; its witness class and task-root semantics differ from the contract. | The contract, engine, verifier and exhaustive check are the current statement. | `reports\AUDIT-B-research-and-paper.md` B2, `reports\V03.md` section 6 | T02 |
| 34 | The exhaustive check ran at revision 2.2 to bounds S3 and S4 only (3 and 4 events). The 5-event bound is pending, about 71 minutes on an idle machine. | S3: 95,219 logs, 177,148,945 behaviours; S4: 2,129,336 logs, 653,047,115 behaviours; 0 violations at both. | `paper/e4x/SUMMARY.md` | You (run the command in `reports\V03.md` section 4) |
| 35 | Revision 2.2 was applied to the engine and to `rb-verify` by one run, so the two are not independent implementations of it. The independent evidence is the exhaustive checker, which imports neither. | Logged in `docs/AI_USE_LOG.md`. | `docs/AI_USE_LOG.md` (V03) | Optional: an independent re-derivation |
| 36 | The fence's own copy of rule R4(b) is still revision 2: it over-refuses a few reads that revision 2.2 leaves clean. That is safe (over-refusal only). The R2s branch has the fix. | | `reports\V03.md` section 7 | R2s |
| 37 | `bundle.json` names `closure_spec.md@2`, not 2.2. | A receipt built by a revision 2 engine could fail check 3 on a log with a clean tombstone. None exists outside tests. | `reports\V03.md` section 7 | A contract decision |
| 38 | Soundness covers commission faults. A fault that makes a task not create a record is outside it unless repair-time rule R5 catches it. | The receipt records the class and whether R5 fired. | `contracts/closure_spec.md` section 1 | Not closable: a modelling limit |
| 39 | Redo of language-model agents is distribution-level, not exact, and needs recorded model responses for twins. Not built. | Scripted agents give exact twins. | `contracts/bundle.md` section 7.3 | P1 |

## 5. Process

| # | Limit | State today | Closed by |
|---|---|---|---|
| 40 | The local repository has no remote (`git remote -v` is empty on 1 Dec), so CI has never run: the PostgreSQL tests run only in CI or with a local database. SEED needs the repository shared with tech@seedglobaleducation.com. | The orchestrator's notes say the history was scanned for secrets and that the push needs the owner's sign-in. If the push has happened since, this row is out of date. | You |
| 41 | Every row of `docs/AI_USE_LOG.md` says human review is pending. | | You |
| 42 | The mentor call is not booked as far as this run knows. Missing it disqualifies the team. | | You |
| 43 | The operator console and its API (R6) are verified on the simulation host only (`RB_CONSOLE_BACKEND=simulation`, 4 Dec). The live flow on the real stack (`RB_CONSOLE_BACKEND=gateway`) and the console container build have not been run: R2b had not merged, and the real gateway must serve `/control/v1/incidents`, `.../graph`, `.../receipt`, `.../bundle` and `POST /agents/{id}/rollback` first. The three-way comparison is `unavailable` on the real stack, which cannot fork its ledger. Every console screenshot says SIMULATION. | | Final integration pass after R2b merges (commands in `reports/R6.md`) |

Claims that were checked and are **not** limits: both protocol eras work on the public endpoint, with no
401, 403, 421 or 5xx seen by R5a, W29 or this run; `verify_receipt` passes all 8 checks on the
simulation's bundles; the public URL has a valid certificate and survived a reboot (R5a, 1 Dec).
