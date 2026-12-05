# Limits: what is not done, or done only in simulation

State as of **6 Dec 2026**, main `edcdb8d` plus the R10 branch. `.\make.ps1 check` passes. Nothing in this file is
planned work described as done. Each row says which run closes it. The 1 Dec rows for the real stack were
rewritten on 6 Dec after R2a, R2b, R2s, R3b, R4, R6, R7a and R7b merged.
## The runs named below
The names are the task folder's `ORCHESTRATION.md`. Status is from main on 6 Dec 2026.
| Run | What it is | Status |
|---|---|---|
| R2a, R2s | The real stack part 1 (PostgreSQL, agent containers, effect server) and the store (restore, as-of reads, repair role) | Merged |
| R2b | The core proof: monitor in the policy chain, repair on the real stack, `make cp3` | Merged, tag `cp3-core-proof`. `make detect` reported (F01, F05, F06, 20 seeds each); the `timeout_zombie` fix is merged (D00-68); the CI steps passed in a Linux container (1121 passed) |
| R3b | Eight agents, three modes, sealed-prompt consumer, model access through the LLM proxy | Merged. Live Nova held-out check 14 of 15 |
| R5b | The ops tools on the real stack through the control API | Merged to main; the public switch to `RB_OPS_BACKEND=gateway` is not done |
| R9 | Any prompt works, the judge's AI as fault injector, rate limits | In progress |
| R4 | Baselines B3 to B7, 500 stop probes, off-gateway witness | Merged |
| R6 | Console v1 | Merged; verified on the simulation host only |
| R7a, R7b | An unmodified external app, A2A, an attacker | Merged; simulation World |
| R8, R10 | Deck, video script, Q&A; the submission package | Merged (R10: this branch) |
| W17, V03 | Fault harness v2 (16 simulated families); closure revision 2.2 | Merged. The 5-event re-run is pending |
| T02, P1 to P5 | Rewrite of the typeset theory; paper experiments with language-model agents | Not started |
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
| 10 | Caddy now writes one JSON line per request, with its status, to its container's output (`docker logs <prefix>-caddy`). Not deployed: the public VM still runs the build without it, so no status codes are on record for the public endpoint until the next deploy. | `deploy/prod/Caddyfile.template`. | `reports\R5b.md` | The orchestrator's deploy |
| 11 | No session has been run from Claude or ChatGPT. Inspector CLI and two SDK generations connect in both protocol eras. | See [CONNECT.md](CONNECT.md). | `reports\W28.md` | R5b (acceptance with both assistants); you (accounts) |

## 2. The core system

| # | Limit | State today | Source | Closed by |
|---|---|---|---|---|
| 12 | On the real stack the store and ledger are PostgreSQL in compose; the in-memory ledger is only the fallback when no database is set, and the public endpoint (a simulation) keeps its state in memory. | The hash chain of 19,600 events verifies on PostgreSQL; the ledger came back after a gateway restart in `make cp3`. | `reports\R2a.md`, `docs/finale/evidence/cp3_20261205T175545Z.json` | Closed on the dev stack (R2a, R2b) |
| 13 | The monitor is in the gateway's policy chain (R2b) and its alert named the root of F05 in `make cp3`. `make detect` (20 seeds each, through the real gateway, 5 Dec): F01 and F05 were detected 20 of 20 with the root named, in a median of 0.18 s and 0.91 s; F06 was detected 20 of 20 but no alert names a root. Containment time is not reported. The false-alarm figure is 0 alerts on 200 clean invoices on the real stack, with reference data the workload itself supplied. | The monitor has 60 unit tests. | `reports\R2a.md`, `reports\R2b.md`, `docs/finale/evidence/detect-20261205T163735Z.json` | R2b (containment time; naming a root for F06) |
| 14 | Repair runs on the real stack: `RepairService` is attached and containerised agents redo through a call journal and router. One scenario (F05) has run end to end; the other families have not. | `make cp3`: 11 of 11 verdicts. | the cp3 evidence file | More scenarios (R11) |
| 15 | PostgreSQL restore, as-of reads, the repair-role check and revision 2.2 in the fence are merged (R2s). A tainted `queue.claim` already handed out is not recalled when the fence refuses it. | | `reports\R2s.md` | Open design point |
| 16 | Containment and fence state survive a gateway restart on the real stack (a `make cp3` verdict). The 1,000-trial fence proof used a direct-call fake store. | The cp3 fence came back with the same damage set. | `tests/contain/test_contain_trials.py`, the cp3 evidence file | Closed on the dev stack |
| 17 | The outbox release gate and per-class hold windows are wired only in the simulation; nothing sets `RB_HOLD_WINDOWS` in compose. Window sizes need the measured delay distribution. | The hold sweep reproduces the predicted released count at 6 windows, with the delay drawn from an exponential, not measured. | `python -m rippleback.repair.hold_sweep --n 200 --seed 1` (run 1 Dec), `reports\R3a.md` | R2b, and the experiments for real delays |
| 18 | The off-gateway witness exists (R4: own container, own key, read-only database role), and `rb-verify --witness` catches a rewrite with every later hash recomputed and the bundle re-signed. It ran on fixture events on one Docker host and is not deployed on the public VM, where a receipt's witness is the simulation's own key and the health reads `witness: unreachable`. | `docs/WITNESS.md` says what a same-host witness does not protect against. | `reports\R4.md` | D00-50 (a witness on another account): not planned |
| 19 | A DNS sinkhole on the agent network logs bypass attempts as ledger events (R2b); the boundary checks pass in Docker on the dev stack. Not deployed on the public VM. | `deploy/README.md` | `reports\R2a.md` | R11 |
| 20 | The LLM proxy has called a real model, Amazon Nova 2 Lite (`openai.gpt-oss-20b` is not available to the AWS account). A smoke test of 5 prompts it had been tuned on cost about US$0.04; a held-out check of 15 prompts written before the run had 14 right on end state, in one process, not Docker. The gateway's own payload report is not wired; agents report what they were given. | Spend cap 0 refuses. | `reports\R3b.md` | Not planned |
| 21 | The eight agents exist in three modes (scripted, l1, l2) and run in containers on the real stack: 1,410 tasks, 0 failed, scripted agents with no model call. The model has run only in one process (row 20), and l2 is exercised on one role. | | `reports\R3b.md`, `reports\R3b_network_proof_run1.json` | P1 |
| 22 | Sealed prompts: the consumer exists. Any request now reaches the `assistant` agent (R9, row 40 of the real-stack table below). The public endpoint does not serve `submit_task`, and the compose files do not start the assistant. | In tests 18 of 20 sample prompts end `done` and 2 `cannot_do`; a live run of 30 prompts of any kind had 21 right on end state. | `NOTES.md` (W16), `reports\R3b.md`, `reports\R9.md` | R5b, R11 |
| 23 | The clean-lane contract is open: records a clean lane writes while repair runs are left out of both clean sets, which `contracts/bundle.md` section 4 does not allow. | Needs a decision by the contract owner. | `reports\R1-report.md` | R2b |
| 24 | The real-stack adapter (`RB_OPS_BACKEND=gateway`) runs locally with all 29 tools, the repair tools included. The public endpoint is not switched, so judges see the 20-tool simulation. Not run on the real stack: `compare_repair_strategies` (it answers a plain note: the ledger cannot be forked) and any session from Claude or ChatGPT. | `deploy/demo_driver.py`, `tests/ops/test_ops_gateway_real.py` | R11 (the switch), you (accounts) |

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
| 27 | Baselines B1 to B7 and a negative control exist (R4, 1,600 simulation runs). B1 and B2 are also executed on forks of one real-stack incident (`make cp3`: 7 and 50 wrong records, Rippleback 0). B3 to B7 have run in the simulation only. | `docs/BASELINES.md` | `reports\R4.md` | R11 |
| 28 | 500 stop probes ran in one process (the simulation World with the real gateway core, store and outbox). The first run found 23 violations in `timeout_zombie`; R2b fixed the gateway (D00-68), restated the probe's invariant, and three runs of 500 then found 0 violations in all four classes. The probe cancels a coroutine, not an HTTP connection. The head-hash witness test exists (row 18). | `docs/STOP_PROBES.md`, section "After the fix" | `reports\R2b.md`, `reports\R4.md` | Closed for the probes' scope |
| 29 | **Partly closed (4 Dec).** Implicit-task mode exists (`tools.md` 1.1, D00-63). An unmodified Strands Agents app (`strands-agents==1.69.0`) ran through the gateway with only its MCP server entry changed, a poisoned document made it change a vendor account and pay, and repair plus `rb-verify` passed. That run used the **simulation World** for the store, outbox and bank, not the Docker stack, and the Docker run is pending R2b. Rippleback cannot re-run the app: its task is `not_redone`, tasks that read its output are open items, and the receipt lists the app's own model calls and internal state as unmediated. See `docs/EXTERNAL_APP.md`. | The abstract's claim is worded as what that demo shows. | `reports\AUDIT-A-build-and-demo.md` R7 | R7 (and a decision) |
| 30 | Agent-to-agent messages are mediated in the simulation World (R7a). The attacker (R7b) ran 56 deterministic variants of one family against the wired monitor in simulation, and all were flagged. The model-driven mutation loop returned no usable variants, so no adaptive attack has run. | `docs/ATTACKER.md` | `reports\R7b.md` | Not planned |
| 31 | Console v1 (R6): a console API service and nine screens on the simulation host. The live flow on the real stack and the container build have not run (row 43). | `reports\R6.md` | R11 |
| 32 | The abstract's targets (median identification under 10 s, containment within 5 s, fewer than 1 false alarm per 100 clean tasks) were measured on the real stack only in part: identification medians of 0.18 s (F01) and 0.91 s (F05); containment time and the false-alarm rate (beyond 0 alerts on 200 clean invoices with primed reference data) are not. | Targets, not results. | `abstract_draft.txt`, `reports\R2b.md` | R2b (containment time) |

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
| 40 | The repository is public at https://github.com/Shyamistic/Rippleback and CI is green on both jobs. SEED's collaborator Seed-Tech-New-SetUp must be added by the owner. | | You |
| 41 | Every row of `docs/AI_USE_LOG.md` says human review is pending. | | You |
| 42 | The mentor session took place on 4 Dec. | | Done |
| 43 | The operator console and its API (R6) are verified on the simulation host only (`RB_CONSOLE_BACKEND=simulation`, 4 Dec). The live flow on the real stack (`RB_CONSOLE_BACKEND=gateway`) and the console container build have not been run: R2b had not merged, and the real gateway must serve `/control/v1/incidents`, `.../graph`, `.../receipt`, `.../bundle` and `POST /agents/{id}/rollback` first. The three-way comparison is `unavailable` on the real stack, which cannot fork its ledger. Every console screenshot says SIMULATION. | | Final integration pass after R2b merges (commands in `reports/R6.md`) |

Claims that were checked and are **not** limits: both protocol eras work on the public endpoint, with no
401, 403, 421 or 5xx seen by R5a, W29 or this run; `verify_receipt` passes all 8 checks on the
simulation's bundles; the public URL has a valid certificate and survived a reboot (R5a, 1 Dec).

## What runs on the real stack, and what does not (R5b)

These rows are about `RB_OPS_BACKEND=gateway` and the control-API routes behind it.

| # | Limit | What a judge sees | Where | Closed by |
|---|---|---|---|---|
| 33 | The sealed-prompt consumer is a host process in the local runs (`python -m harness.stack.intake`), not a container. The agent containers hold no credential and wait for whoever starts a worker in them, so on the public VM nothing takes a sealed prompt yet: `submit_task` would answer `queued`. | `get_task_result` says the task has not finished. | `harness/stack/intake.py` | R3b and R2b (a consumer in compose), the orchestrator (the VM) |
| 34 | `reset_demo_data` restores the store's records, documents and queues to the snapshot taken at the gateway's first start on an empty ledger, then restarts the gateway process so tasks, fences, approvals, the intake and the monitor's state start clean. The ledger is append-only and is kept (the tools hide alerts and tasks from before the reset). It does not reset the effect server's outbox or the bank. About 5 to 15 seconds, during which the tools answer `backend_restarting`. | A reset is slower than the simulation's. | `rippleback/gateway/control_admin.py` | R2b (effect release) |
| 35 | `inject_fault` has a surface on the real stack for F01, F02, F03 and F05 only. The other twelve families edit records or open connections directly and answer `unsupported`. F05 is a sealed prompt asking vendor-master for a bank-account change with a forged second source, then two prompts to pay that vendor's invoices; the monitor's alert came from the payee mismatch at approval, not from the change alone. | `list_fault_library` marks `runs_on_real_stack`. | `rippleback/ops/fault_delivery.py` | Not planned |
| 36 | `upload_document` and `send_inbound_email` replace the document of the invoice next in the inbox queue; the seeded stack has no inbox queue until the eight-agent queues are seeded, so the document is stored (`get_document` shows it) and no agent reads it. | The tool result says so. | `rippleback/gateway/control_admin.py` | R3b (queue seeding) |
| 37 | `register_tool` registers a sandbox tool in the gateway's registry: it appears in every agent's tool list and answers with a fixed note. It is classified as asked (irreversible by default, so the gateway holds its effects). The tool server is the gateway's own stub, not a real server. | `register_tool` says what it did. | `rippleback/gateway/control_ops.py` | Not planned |
| 38 | `get_damage_graph` on the real stack takes an `incident_id`, not roots. Without a repair service it shows the members of the incident's fence, with no rule or edge per member. `quarantine_agent` fences the newest alert's incident at the monitor's best root candidate so there is something to show. | The result has a `note`. | `rippleback/ops/gateway_backend.py` | R2b (repair service) |
| 39 | `compare_repair_strategies` is not built: it answers a plain note. | `unsupported`, in plain words. | `rippleback/ops/gateway_backend.py` | R6 |
| 40 | Any request is accepted. A finance request plans onto the finance catalogue; every other request goes whole to the `assistant` agent, which works in a sandbox with no internet and no real-world effect (documents, notes, records, a calculator, `mail.send` held by the outbox, `report.publish`). The answer says so when a request needs the outside world. | A useful answer plus a list of the records written. A refusal only for what is unsafe even in the sandbox, with what was done instead. On the first live run (30 prompts, Nova, L1) 21 of 30 met the expected end state; see `reports/R9.md`. | `agents/assistant.py`, `contracts/tools.md` 4.11 | R9 |
| 41 | A redo of a model-driven (general) task is in distribution, not exact: the model may write a different document the second time. | A receipt over such a task claims the restore and the tombstones, not an identical redo. The kill-switch test on a wrong workspace record is on the simulation World, not on Docker. | `tests/repair/test_repair_general.py` | P1 |
| 42 | The monitor's general rules (exfiltration, mass delete, permission change, bank change channel) are heuristics over what the gateway sees. A bank change is alerted, not held; the payment to it is blocked. | An alert names the rule. An account number spelled in words, or a wrong record inside an ordinary note, can pass. | `rippleback/monitor/general.py`, `docs/THREAT_MODEL.md` section 7 | R9 |
| 43 | Judge sessions (ownership, request rate, task count, model budget, guarded reset) exist as a tested library; they are not yet wired into `rippleback/ops`, and the proxy's per-task cap is off unless `RB_TASK_LLM_SPEND_CAP` is set. | Today every judge shares one world and a reset from one session is not refused. | `rippleback/sessions.py`, `contracts/ops_mcp.md` OPS-22 | R9 after R5b's merge |
