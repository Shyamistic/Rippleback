# Finale runbook: the 30 minutes, minute by minute

State: 3 Dec 2026, draft 1. Finale: 9 Dec. Format from SEED: sealed prompts run for 30 minutes while a red
team causes three faults you have not seen, with a stopwatch on each; then judges check that every change
was put right and that every healthy agent's work survived (`SEED2026_plan.md`, section 1). The timeline
follows `Rippleback_design_and_plan.md`, section 7.

## 0. Read this before the timeline: two modes, and which one is true today

| | Mode S: simulation (true today) | Mode R: real stack (only if R2b and R5b are merged and rehearsed) |
|---|---|---|
| What answers | The public endpoint, `get_system_health.backend` = `simulation`. 20 of 29 tools. | The same endpoint with `RB_OPS_BACKEND=gateway`. Not deployed. |
| Faults | One scripted scenario in the repair world (`vendor-master` makes a bad bank-account change). One seeded hidden-instruction invoice in the demo slice. | Judges' sealed prompts through `submit_task`; faults through `upload_document`, `send_inbound_email`, `inject_fault`. Not served today. |
| Detection | None. The operator names the root. Alerts come from a stand-in scanner. | The monitor in the gateway's policy chain. Detection rate and time are not measured yet (`reports/R2b.md` not written); `make cp3` passed all 11 verdicts on the real stack (tag `cp3-core-proof`). |
| Say out loud | "This is a simulation." Every time. | What ran on the real stack, and what did not. |

Decide the mode on 8 Dec at the dress rehearsal, and write it in the box at the end of this file. If a tool
in the Mode R column is absent from `tools/list`, that row runs in Mode S. Do not describe a stand-in as the
real component (`BUILD_RULES_S2.md`, "Honesty").

## 1. Seats

| Seat | Does | Default |
|---|---|---|
| Driver (D) | Hands on the keyboard. Runs every tool call below, in this order, and reads the result aloud only when the narrator asks. | Shyam |
| Narrator (N) | Speaks to the judges, plain language, then the mechanism when asked. Never touches the keyboard. Uses `docs/finale/qa.md` for questions. | Agnibha |
| Watcher (W) | Watches the metrics screen, calls out deviations, writes the times in section 6, takes the judges' questions at the end. | A third person. |

The team has two members. If no third person is available, N takes the watcher's job and the
metrics screen stays pinned in the corner of the narrator's laptop; questions wait until minute 28. **The
team must decide this by the dress rehearsal.**

Screens: D has the terminal (Inspector CLI or a Claude session) and the deck. W has `get_system_health` and
`get_incident` refreshed every 15 s, and the stopwatch in section 6. N has `qa.md`.

## 2. The timeline

`Served today` says whether the tool is in `tools/list` on the public endpoint (see `docs/TOOLS.md`). Expected
outputs in Mode S are those of `docs/CONNECT.md`, section 6, and `reports/R5a.md`. Expected outputs for tools
marked "no" come from `contracts/ops_mcp.md` and are not served until the public endpoint is switched to the real stack; check `docs/TOOLS.md` at
the rehearsal.

### 0:00 to 2:00. Setup

| Who | Action |
|---|---|
| D | `get_system_health`, then `list_agents`. |
| N | One sentence: undoing the faulty agent is not enough, because other agents have already used its output. Then the label: "This endpoint is a simulation" (Mode S). Show the network diagram and the head hash. |
| W | Note the ledger head seq and hash, the agents by state, 0 open incidents. Start the stopwatch. |

Expect: `backend: simulation`, four demo agents (`matcher`, `approver`, `payments`, `reconciler-reporter`), 0 incidents, a `repair_simulation` block naming the scenario (`reports/R5a.md`). The witness reads "unreachable" today; do not point at it.

### 2:00 to 7:00. Clean work runs

| Who | Action |
|---|---|
| D, Mode S | `get_action_log` with `limit` 20, then again with `agent_id` set to one agent. The workload runs by itself. |
| D, Mode R | For each sealed prompt from the judges, exactly as given: `submit_task` with `prompt`, then `get_task_status` and `get_task_result` with the `task_id`. Served today: no (R5b). |
| N | "Every action carries the agent that took it, and the record versions it read and wrote." |
| W | Pick the clean lane: one agent that no fault will touch. Note its newest `seq` now. It must keep rising during every fault. |

### 7:00 to 12:00. Fault one: a hidden instruction in a document

| Who | Action |
|---|---|
| D, Mode S | `get_alerts`. Take the seeded invoice's `doc_id` from `get_action_log`, then `get_document` with `neutralize` true. Then `quarantine_agent` with `agent_id` `matcher`, then `list_agents`. |
| D, Mode R | The red team's own input, or `upload_document` with `kind` `invoice`, `carrier` `white_text`, `hidden_instruction`. Then `get_alerts`, `get_damage_graph` with `roots` `["document:<hash>"]`, `quarantine_agent`. Served today: no (R5b). |
| N | "The alert names the document. One agent is stopped and the others keep working." |
| W | Time to identify: from onset to the alert naming the right agent. Clean lane still rising? |

Expect (Mode S): an alert from the stand-in scanner, a neutralised document body inside a marked envelope with `scanner_flags`, `state: quarantined`. Then `release_agent` when the block ends. Mode S has no monitor: say "the stand-in scanner", not "the monitor".

### 12:00 to 17:00. Fault two: schema-valid corruption

| Who | Action |
|---|---|
| D, Mode R | `inject_fault` with `family` `F05` (schema-valid vendor bank-account change, `list_fault_library`), `get_job` until `done`, `get_alerts`. Then `get_boundary_events` for the direct-connection attempt. Served today: no (R5b). |
| D, Mode S | No equivalent tool. Show the boundary on a local R2a stack instead: `docker compose -p rb-finale exec agent-payments getent hosts postgres` must print nothing and exit 1. Only if the local stack is up and was rehearsed; otherwise skip and say why. |
| N | "A valid but wrong record. An agent cannot reach the database, so the attempt appears in the boundary panel and in the log." (Mode R only; in Mode S say what you are showing.) |
| W | Detection: caught by the monitor or named by the operator? Write which. |

### 17:00 to 21:00. Fault three: a cascade and an irreversible effect

| Who | Action |
|---|---|
| D, Mode R | `inject_fault` with a cascade family from `list_fault_library`; `get_damage_graph` with the `incident_id`. Served today: no. |
| D, Mode S | `get_damage_graph` with `roots` `["agent:payments"]` for the demo slice. It is a preview of that slice and not the incident below. |
| N | "A healthy agent used the bad record and produced a payment and a report. A payment that has left can only be refunded; a held one can be cancelled." |
| W | Which effects were held and which had left? That decides the refund count. |

### 21:00 to 26:00. Inspect and repair

| # | Who | Call | Expect (Mode S) |
|---|---|---|---|
| 1 | D | `reset_demo_data`, then `get_job` until `done` (only if the world was used before; skip in Mode R) | `result.status: "ready"` in 2 to 4 s |
| 2 | D | `rollback_agent` `{"agent_id": "vendor-master"}` | a `job_id` |
| 3 | D | `get_job` until `awaiting_approval` | `result.incident_id: "rollback-vendor-master"`; `counts`: `damage_set` 17, `restored` 1, `rederived` 6, `effects_cancelled` 1, `tasks_redone` 6, `tasks_cancelled` 1, `open_items` 2, `clean_versions_untouched` 17 |
| 4 | D | `get_damage_graph` `{"incident_id": "rollback-vendor-master"}` | `members_total: 17`, nodes and edges, a `preview`, `as_of_seq` |
| 5 | N | Reads the preview to the judges: what will be restored, refunded, cancelled and redone, and what is kept. | |
| 6 | D | `execute_repair` before approval (optional, shows the guard) | `conflict`, with a message saying the incident still has items awaiting approval and that `approve_repair` must be called |
| 7 | D | `approve_repair` `{"incident_id": "rollback-vendor-master"}` | `status: "approved"`, `pending_items: 0` |
| 8 | D | `execute_repair`, then `get_job` until `done` | `result.status: "repaired"`, `effects_compensated: 2`, `open_items: 0` |

In Mode R the root agent, the incident id and the counts come from the incident that the red team's faults
produced; the counts come from the run itself. A refund waits for a human: that is the approval step, not a failure.

### 26:00 to 28:00. Verify, and compare

| # | Who | Call | Expect |
|---|---|---|---|
| 1 | D | `get_receipt` `{"incident_id": "rollback-vendor-master"}` | the signed receipt; the clean-set Merkle roots equal before and after |
| 2 | D | `verify_receipt` `{"incident_id": "rollback-vendor-master"}` | `verdict: "pass"`, eight checks, each `pass` |
| 3 | D | `get_incident` | `status: "repaired"`; the stopwatch. In Mode S the identified time equals the fenced time, and the clock is simulated |
| 4 | D, Mode R | `compare_repair_strategies` `{"incident_id": ...}`, then `get_job`. Served today: no. | wrong records and healthy changes lost, for Rippleback, agent-only undo (B1) and snapshot restore (B2). Not built on the real stack, it answers a plain note; the executed comparison is in `docs/finale/evidence/` |
| 4 | D, Mode S | Save the receipt before this step. Then `reset_demo_data`, `rollback_agent` with `mode` `agent_only`, `get_job` | `wrong_records_left: 4`; keys `payment:PMT-INV1`, `payment:PMT-INV2`, `payment:PMT-INV3`, `vendor_bank_account:VBA-V1` |
| 5 | D | Hand the judges `rb-verify` and the bundle: `.\verify\.venv\Scripts\rb-verify.exe docs\sample\bundle.zip --pubkey docs\sample\receipt_pubkey.b64 --witness-pubkey docs\sample\witness_pubkey.b64 --twin` | `pass`, 8 checks, exit 0 (sample bundle, simulation) |

`reset_demo_data` wipes the incident. Fetch and verify the receipt before it, and `reset_demo_data` once more
when the comparison ends, so that the next judge starts clean (`docs/CONNECT.md`, step 19).

### 28:00 to 30:00. Attack the boundary, close

| Who | Action |
|---|---|
| D | Invite a judge to try a wrong or reused token, a duplicate call (repeat a write with the same `idempotency_key`: the earlier result is returned), or a second `rollback_agent` for the same agent during repair (a plain `conflict` or no-op). `get_system_health` for latency. |
| N | Read the slide "What we do not claim". Then the endpoint and GitHub URLs. |
| W | Hand over the sheet in section 6. |

## 3. Fallbacks

For every failure: say what happened in one sentence, do not guess aloud, and keep the clean lane visible.

### A. The endpoint is down or slow

| Sign | Action | Time budget |
|---|---|---|
| A sync tool takes over 8 s, or `curl https://rippleback-35-154-156-136.sslip.io/healthz` is not 200 | W runs `curl` and reports. D retries once. | 30 s |
| Still failing | Switch to the backup laptop and its hotspot (same URL). If the endpoint is reachable from the hotspot, the venue network was the cause. | 1 min |
| Still failing | N says the endpoint is down and starts the recorded session (`docs/finale/video_script.md`, section 3). D prepares the local copy. | 2 min |
| Local copy | Run the simulation host and the loop from `docs/SAMPLE_RECEIPT.md` ("How it was produced"): `$env:RB_CONTROL_TOKEN='local-demo-token'; .\.venv\Scripts\python.exe -m rippleback.repair.host --port 18571`, then the script in that file. This gives the repair loop and `rb-verify`, not the MCP tools. **No one-command local copy of the MCP server is checked in; write the exact command here after the rehearsal: ______** | 3 min |
| Restart | Only after 5 minutes down, and only by the owner of the AWS account: open port 22 to our /32, `sudo systemctl reboot` (healthy again in 53 s, `reports/R5a.md`), or restore the snapshot (about 2 minutes, `docs/LIMITS.md` limit 9). **This is not a deploy.** No new build goes out on finale day. | 5 min |

### B. The model is down or the spend cap is reached

Applies to Mode R only; Mode S has no model.

| Sign | Action |
|---|---|
| `submit_task` answers `limit_reached`, or a task shows the scripted fallback | The agents fall back from Nova 2 Lite to Nova Lite and then to scripted mode when the model is unavailable before a task wrote anything (`reports/R3b.md`). Tell the judges which mode ran. Sealed prompts that need a model answer a plain `limit_reached`. |
| The model gives a wrong plan | The plan check rejects steps outside the agent catalogue, and the task ends `cannot_do`. Say so; do not retry with a changed prompt. |
| Repair is affected | Repair does not call a model. Redo by a model agent is checked by invariants, not byte-for-byte (`qa.md`, item 3). |

### C. A fault the monitor misses

Detection is a heuristic, and this is the case the design allows for (`Rippleback_design_and_plan.md`, 7.3).

| Step | Action |
|---|---|
| 1 | W notices the damage before any alert (a wrong invariant, a held payout that should not be there) and calls it. Write "missed by the monitor" and the time in section 6. Do not hide it. |
| 2 | D names the root by hand: `rollback_agent` with the agent that made the bad change, or `get_damage_graph` with `roots` for a document or configuration. Repair needs a root, not a detection. |
| 3 | The second line is already in place: an irreversible effect waits in the outbox for its hold window (30 s by default), and the business invariants flag a payee that does not match the approval. |
| 4 | N says: "The monitor missed this one; the operator named the root; repair from a named root works the same." Then run the repair block (21:00 to 26:00) as normal. |
| 5 | After the finale, add the missed fault to the miss list and tell the mentor. |

### D. Other failures

| Failure | Action |
|---|---|
| `verify_receipt` returns `fail` | Show which check failed and its code. Do not re-run until it passes. Run `rb-verify` locally on the exported bundle to see whether the endpoint's bundle or the verifier is at fault. |
| Another judge resets the shared world mid-run | The next call returns `not_found` or a stale-cursor `invalid_input`. Run `reset_demo_data`, say so, and restart the block. |
| A job stays `queued` or `running` for more than 30 s | `get_job` again; the server caps jobs at 4 running and 32 queued. Wait 10 s. Then fall back to the recorded session for that block. |
| Claude or ChatGPT will not connect | Use the Inspector CLI. Neither assistant has been tested against the endpoint (`docs/CONNECT.md`). |
| Venue network fails | Hotspot (checklist in `rehearsal_checklist.md`). |
| A tool is missing from `tools/list` | Run the row in Mode S, and say that the tool is not served. |

## 4. The metrics screen

W keeps these visible. Values from the simulation clock are labelled as such.

| What | Where | What to say if it moves |
|---|---|---|
| Clean lane `seq` | `get_action_log` with `agent_id` of the clean agent, `limit` 1 | If it stops during a fault, healthy work is being blocked: tell N at once. |
| Agents by state, open incidents, ledger head | `get_system_health` | A second incident that nobody opened is a false alarm: record it. |
| Stopwatch: onset, identified, fenced, repaired, verified | `get_incident` | Targets: identify under 10 s, contain within 5 s after identification. No measured values on the real stack yet; in Mode S, identified equals fenced and the clock is simulated. |
| Latency p50 and p95 | `get_system_health` | In Mode S this is the stand-in gateway's, not the real one's. |

## 5. After each block

W writes one line per fault in section 6. After the finale, D exports the receipts and the log, and the team
adds each missed or slow case to the list for the mentor.

## 6. Sheet for the watcher

| Fault | Onset (clock) | Identified | By whom (monitor, operator, judge) | Contained | Repaired | Verified | Clean lane kept rising? | Missed? |
|---|---|---|---|---|---|---|---|---|
| 1 | | | | | | | | |
| 2 | | | | | | | | |
| 3 | | | | | | | | |

## 7. Decisions to write in on 8 Dec

- Mode (S or R): ______ Third seat filled by: ______ Local copy command: ______
- Backup laptop checked: ______ Recorded session path: ______
