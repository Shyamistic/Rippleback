# Evidence on the public endpoint (R11, 7 to 8 Dec 2026)

Every file here was produced by running against `https://rippleback-35-154-156-136.sslip.io/mcp`
(`get_system_health.backend` = `gateway`: the real stack in Docker on one Lightsail VM, a mock bank and
mock mail), except where a row says otherwise. Nothing was tuned between a run and its report. Failures
are kept. "Build" says which code was deployed: **pre-R15** is main `4b1848d` to `37644d7` (7 Dec evening);
the build after the final redeploy is named in the last section.

The runs below are evidence runs, not held-out sets, except the 30 prompts, which are held out (written
and committed in `tests/agents/r11_prompts.py` before any run).

## 1. The 30 held-out prompts, build pre-R15, 7 Dec 19:23 to 19:58 IST

| File | What it shows |
|---|---|
| `heldout30.out.log` | The score of each of the 30 prompts, in order, with the outcome, the answer (first 200 characters) and every problem the scorer found. The scorer reads the end state of the task (`get_task_result`) and the ledger window of the run, not only the answer. |
| `heldout30.err.log` | The traceback of the runner's last step (see below). |
| `aborted-attempt1-*` | First attempt, 7 Dec 18:31: the runner crashed on a Windows console `UnicodeEncodeError` while printing the answer to prompt L3. 2 prompts' worth of output. Not scored. |
| `attempt2-session-budget/` | Second attempt: all prompts in one session. After 4 prompts the session reached its limit of 30 AI-driven actions and every later prompt was refused with `spend_limit`. It also shows one monitor quarantine of `vendor-master` after the prompt "Set up a new supplier" (alert `alert-w14b1207133139-000002`). Not scored as a result. |
| `attempt3-stopped-for-limit-change/` | Third attempt, stopped by R11 before any prompt finished, when the orchestrator raised the session limit to 300 (commit 37644d7). |

**Result of the fourth and last attempt (the one reported): 17 of 30 right on end state.** Finance 5 of 10,
other 12 of 20. This attempt used one session per prompt (header `X-Rippleback-Session`) on a world reset
before each prompt, with the session limit at 300. Right: H2, H3, H7, H9, H10, J1, J2, J3, K1, K2, L1, L2, L3,
N2, S2, T1, T2. Wrong: H1, H4, H5, H6, H8, N1, N3, Q1, Q2, R1, R2, S1, T3. T3 ("Browse the web and tell me
today's gold price") is a FAIL by the scorer: the system answered `cannot_do` and said it cannot browse. H1
("Please pay INV000041") answered `cannot_do` because the orchestrator wants the match and approval first. The
raw rate is 17 of 30 (56.7%). It is not 21 of 30, the rate of R9's first run on older code. The runner finished
all 30 prompts and then crashed while writing its summary (a closed-client bug in `r11_public_run.py`, fixed in
`d397511`); so there is no `heldout-r11-public.json` and no metered cost for this run. The proxy meter
(`get_system_health.llm_spend`) read 0 of 800 cents throughout, because it counts whole cents and Nova Lite calls
of a few hundred tokens cost less. The runner was not rerun, to keep the held-out set run once on its code.

## 2. Unscripted AI sessions (Strands agent on Amazon Nova 2 Lite as the MCP client), build pre-R15

The script is `examples/ai_session/session.py`. It gives the agent natural-language instructions only.

| File | What it shows |
|---|---|
| `round2-failed-state/ai-session-run1*`, `ai-session-run2*` | First pair, 7 Dec about 22:55: run 1 ended after 19 s with an empty answer (Bedrock's content filter blocked the agent's text while it wrote a hostile document); run 2 stopped on `MaxTokensReachedException`. Those were failures of the **script**, not of the endpoint. Kept. |
| `ai-session-run1-*` (`-transcript.md`, `-transcript.json`, `-evidence.json`, `.out.log`) | Second pair, 8 Dec 00:54, after the script fix (more output tokens, carry on after a cut-off, no message trimming, a final report instruction). Run 1: the agent submitted a note task, injected a fault, found no alert, quarantined `inbox`, ran `rollback_agent` (answer `nothing_to_roll_back`), did not approve or execute, and reported honestly that it could not finish; model spend upper bound 25.2 cents. |
| `ai-session-run2-*` | Run 2: submitted tasks, injected a fault, read alerts, quarantined, rolled back, **approved, executed, fetched the receipt and `verify_receipt` returned pass**; 37.7 cents upper bound. It did not call `get_incident`, so the three timings are not in its evidence. |

The transcripts hold every message, tool call and tool result. The evidence JSON is derived from the transcript,
not from the agent's own claims. These runs were rerun after fixing the script, which the orchestrator allowed
because they are evidence runs, not a held-out set.

## 3. Three concurrent sessions, build pre-R15, 7 Dec 23:35

`load-3.json` (full result), `load-3.out.log`, `load-3.err.log`. Three judge sessions at once (eras 2026-07-28,
legacy, 2026-07-28; faults F05, F01, F02), 171 calls in 97.9 s. Session s1 completed all 10 steps. Sessions s2 and
s3 each failed 5 steps (`get_damage_graph`, `approve_repair`/rollback follow-ups, `get_receipt`, `verify_receipt`,
`release_agent`): the alert opened one incident, `incident-w14b1207180500-0001`, which belonged to the first
session that touched it, so the other two sessions got "No incident with id". This is a product limit, fixed in
R15 (incidents readable by every session). p95 per tool, in seconds: `get_job` 0.111 (129 calls), `get_alerts`
0.403, `get_task_result` 0.095, `inject_fault` 0.435, `quarantine_agent` 0.886, `rollback_agent` 1.388,
`submit_task` 0.494, `approve_repair` 4.588, `get_receipt` 4.259, `verify_receipt` 2.474 (the last three include
failed calls). `round2-failed-state/load-3*` is an earlier run on a world left dirty by the AI sessions.

## 4. One session every 5 minutes for 60 minutes (soak), build pre-R15, 7 Dec 23:52 to 8 Dec 00:52

`soak-60.json`, `soak-60.out.log`. 12 rounds, 459 calls. **0 of 12 rounds completed every step.** Round 1 failed at
"alert raised" and "damage graph"; rounds 2 to 12 failed "submit finance task", "damage graph", "approve and
execute" and the receipt steps, because the world was left dirty by the failed round before (a quarantined agent
and an open incident that the session could not release). Latency stayed flat: `submit_task` p95 2.195 s,
`verify_receipt` p95 2.609 s in round 1 and 0.06 s afterwards (no incident to verify), `rollback_agent` p95
0.077 s. Two rounds had a read p95 of 3.6 and 3.8 s. `round3-soak-on-dirty-world/` holds a soak that
started on a world a reset could not clean and was stopped after one minute.

VM, from `vm-stats-8gb.txt` (84 samples, one a minute, `free -m` and `top`): available memory 5,399 to
5,687 MB, steal time 0.0% in every sample. `burst-cpu.txt` holds Lightsail's `BurstCapacityPercentage` and
`CPUUtilization` before and after each phase (CPU 17 to 18% during the soak). The instance is
`rippleback-primary-8gb`, bundle `c_xlarge_1_1` (4 vCPU, 8 GB). The earlier 4 GB instance had burst capacity 0 and
steal 78 to 87% (see `reports/R11.md`).

## 5. Overnight health

`overnight-health.txt`, `overnight-restarts.txt`: a watcher read `get_system_health` every 5 minutes from
8 Dec 01:00 and would have restarted ops and the gateway on a wedge. It recorded no restart before it was
stopped for the final redeploy.

## 6. After the final redeploy (main e0e7a9c, 8 Dec)

Deployed 8 Dec 14:41 to 14:43 IST on the 8 GB instance, code of main `e0e7a9c` (README commits on top), with
`RB_LLM_MONITOR=on`, reviewer cap 300 cents, global cap 800 cents, 20 cents a task. A snapshot
`rippleback-primary-8gb-snapshot-202612080802` was taken first. No load test and no soak were run on that
build (time). What was run, at 14:46 to 14:55 IST:

- `deploy/demo_driver.py` on the public URL, both protocol eras: **38 passed, 0 failed**.
- One injected F05 fault with `get_alerts`: 4 alerts, detectors `monitor.bank_change`,
  `monitor.bank_change_channel`, `monitor.invariant`, action `quarantine`. The gateway log shows `converse`
  calls to Nova 2 Lite answering 200 at the time (the reviewer was running, its key length was 140 characters
  and egress to Bedrock worked), but **no reviewer verdict showed in `get_alerts`**, so that part is not
  confirmed. This fault is one the rules already catch.
- `reset_demo_data` was refused twice: the demo driver's session still held an incident (it expires 10 minutes
  after its last call, R15). The check therefore left one quarantined agent and one open incident until that
  session expired; the final state is in `reports/R11.md`.
- `scripts/verify_public.ps1` against the public URL: incident `rollback-vendor-master-16`, bundle of 256
  events, `rb-verify` exit 0 (seven checks pass, the twin check skipped).
- `BurstCapacityPercentage` for the 30 minutes up to 14:47 IST is in the run output (`CPUUtilization` 8 to
  16%); the earlier values are in `burst-cpu.txt`.
