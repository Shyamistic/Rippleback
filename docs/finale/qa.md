# Jury Q&A

State: 6 Dec 2026, draft 2. A number that no report backs yet is left out, not marked; add it in
`deck.yaml`, then here. `tests/finale/test_deck.py` checks that every answer has at most four
sentences and that every sentence carries a source tag.

**Where sources live.** A path without a prefix is in this repository. `reports/` is the task folder
`.agents/tasks/rippleback-build-2026-11-26/reports/`. `SEED2026_plan.md` and
`Rippleback_design_and_plan.md` sit one level above the repository. "Simulation" means the real engine
code on a simulated world with scripted agents.

---

## A. The questions in the plans

### 1. What if an agent goes around the gateway?

**Answer.** In the Docker stack the agent containers sit on an internal network that reaches only the gateway, and they hold no service credential [1]. From each of the four agent containers the database, store, effect server, bank and mail names do not resolve, a direct call to the bank fails, and the gateway answers [2]. Attempts that Docker drops are not logged yet, because the logged honeypot is still to come [3]. This is network isolation, not a sandbox for hostile code [1].

**Sources.** [1] docs/THREAT_MODEL.md section 2, "Agent network". [2] reports/R2a.md, acceptance table, boundary row. [3] docs/LIMITS.md limit 19.

### 2. What about actions you cannot undo?

**Answer.** Each effect is classed idempotent, reversible, compensable or irreversible, and an irreversible one waits in an outbox for a hold window (30 s by default) before it is released [1]. A payout that already left is refunded as a new effect, and a delivered email becomes an open item on the receipt [2]. In the simulation 2 refunds and 1 cancellation ran and 0 items stayed open [3]. The release gate is wired only in the simulation, not yet in the Docker stack [4].

**Sources.** [1] docs/THREAT_MODEL.md section 2, "Effects"; tests/effects. [2] docs/SAMPLE_RECEIPT.md, "What is in the receipt". [3] docs/SAMPLE_RECEIPT.md, same section. [4] docs/LIMITS.md limit 17.

### 3. A re-run by a language model is not deterministic.

**Answer.** Correct, a redo by a model is not identical byte for byte [1]. Records outside the damage set keep their bytes, with the same Merkle root before and after repair [2]. Redone records are marked and checked by business invariants, and the exact twin comparison holds only for scripted agents because the model-based twin is not built [3]. A model has run only in a 5-prompt smoke test so far [4].

**Sources.** [1] docs/THREAT_MODEL.md section 6. [2] docs/SAMPLE_RECEIPT.md, check 4. [3] docs/SAMPLE_RECEIPT.md, check 8; docs/LIMITS.md limit 39. [4] reports/R3b.md, "Live L1 smoke".

### 4. What about false positives?

**Answer.** The containment ladder is graded, and quarantine is reversible with `release_agent` [1]. The only false-alarm figure we have is 0 alerts on 200 clean invoices on the real stack, and that monitor was primed with the workload's own reference data [2]. We have not measured a false-alarm rate against our target of under 1 per 100 clean tasks [3]. R2b's run is meant to report it, and until then it is PENDING [4].

**Sources.** [1] docs/TOOLS.md, `quarantine_agent` and `release_agent`. [2] reports/R2a.md, "Zero monitor alerts". [3] abstract_draft.txt, Expected Outcomes; docs/LIMITS.md limit 32. [4] reports/AUDIT-A-build-and-demo.md, A2, R2b acceptance.

### 5. What are the overhead and the scale?

**Answer.** A read through the gateway adds 3.2 ms at the median and 4.0 ms at p95, and a write 3.4 ms and 4.4 ms, measured on one Windows machine on loopback with an in-memory ledger and no containers [1]. The real stack ran 800 tasks with a p95 of 0.32 s per task, which is task time and not added latency [2]. The largest network we have run is four agent containers on the real stack and eight agents in one process with a fake model [2][3]. A single gateway is the ceiling, and Airlock's coordinator is reported to saturate near ten agents, so we state our limit and do not imply scale [4].

**Sources.** [1] docs/LIMITS.md, gateway cost paragraph. [2] reports/R2a.md, acceptance table. [3] reports/R3b.md, acceptance table. [4] SEED2026_plan.md, "Questions the jury will ask", item 5 (the Airlock figure is the plan's, taken from the paper and not reopened by us).

### 6. Isn't this Airlock?

**Answer.** Airlock contains faults before they commit, and it reports that the built-in controls of Google A2A and LangGraph contained at most 33.3% of faults [1]. Its paper points to offline recovery work for repair, and its faults are non-adversarial [2]. Rippleback is designed to repair committed damage across black-box agents from a gateway in front of a network it did not build, but so far we have run it only on networks we built [3]. We do not claim record-level provenance or selective containment as ours; the claim is the combination with repair and with a receipt that a separate program checks [4].

**Sources.** [1] abstract_draft.txt, reference 1 (arXiv:2611.06727). [2] Rippleback_design_and_plan.md, 7.9 item 6. [3] abstract_draft.txt, Proposed Solution; docs/LIMITS.md limit 29. [4] .agents/tasks/killswitch-research-2026-11-26/01-competition-and-judges.md, summary; reports/AUDIT-B-research-and-paper.md, B3.

### 7. Isn't this Retro, or intrusion recovery in general?

**Answer.** It is the same lineage: selective re-execution of the affected work [1]. The differences are that the re-execution is done by non-deterministic agents, the effects include money and email, and the agents are black boxes behind a gateway [2]. Because a model's redo is not exact, correctness is judged against a fault-free twin and invariants, and only the scripted case is exact today [3].

**Sources.** [1] abstract_draft.txt, reference 3 (Kim et al., OSDI 2010). [2] Rippleback_design_and_plan.md, 7.9 item 7. [3] docs/LIMITS.md limit 39.

### 8. How is this different from memory rollback, MemTX, REVISE or LangGraph time travel?

**Answer.** They repair inside a memory protocol, one agent or one graph's own state, not committed external effects across agents [1]. We have not run any of them on their own benchmarks, so we make no comparative claim [2]. Some of their code carries no licence we could ship, so a head-to-head belongs to the paper and not to the finale [3].

**Sources.** [1] Rippleback_design_and_plan.md, 7.9 item 8; SEED2026_plan.md, jury item 6. [2] reports/AUDIT-B-research-and-paper.md, B6, "Omissions", item 5. [3] reports/AUDIT-B-research-and-paper.md, B4.

### 9. Your stop does not stop.

**Answer.** The fence is installed under the same lock as every commit, so once it stands nothing tainted becomes readable, and 1,000 concurrent trials had 0 tainted commits [1]. That trial used a direct-call fake store, and fence state is lost if the gateway restarts [2]. The 500 stop probes from the plan are not built yet [3]. A queue item that the fence holds now blocks its queue, so a fenced claim hands out nothing [4].

**Sources.** [1] tests/contain/test_contain_trials.py; docs/THREAT_MODEL.md section 5. [2] docs/LIMITS.md limit 16. [3] docs/LIMITS.md limit 28; Rippleback_design_and_plan.md, 7.9 item 9. [4] reports/R2s.md, section 3.

### 10. What if the orchestrator is the bad agent?

**Answer.** Its task messages are logged like any other input, so everything it caused is in the damage set and nothing else is [1]. The orchestrator writes each plan step as a versioned memory record, so the closure sees it as a cause of that step's task [2]. This has run only in tests with a fake model [3].

**Sources.** [1] SEED2026_plan.md, jury item 7. [2] docs/THREAT_MODEL.md, assumption A5. [3] docs/LIMITS.md limit 21.

### 11. What if the fault came from a document, not an agent?

**Answer.** A root can be a document, a configuration version or an operator's call, and not only an agent [1]. The receipt names the root, and the document is fenced with the rest of the damage set [2]. In the simulation the operator names the root through `rollback_agent`, because no monitor detected the fault [3].

**Sources.** [1] README.md, opening paragraph. [2] Rippleback_design_and_plan.md, 7.9 item 11. [3] docs/LIMITS.md limit 6.

### 12. Can the log be tampered with?

**Answer.** Only the gateway writes the log, which is append-only and hash-chained, and `rb-verify` recomputes the chain [1]. On PostgreSQL the chain head survived a gateway restart over 19,600 events [2]. The off-gateway witness is not built, so the witness key in a receipt is the simulation's own and check 1 shows that nothing changed after the checkpoint, not that a separate party saw it [3]. A database administrator who edits rows is out of scope for now [4].

**Sources.** [1] docs/THREAT_MODEL.md, assumption A4; docs/SAMPLE_RECEIPT.md, check 1. [2] reports/R2a.md, "Chain head survives a gateway restart". [3] docs/LIMITS.md limit 18. [4] docs/THREAT_MODEL.md section 3, out of scope.

### 13. Does the detector just grade itself?

**Answer.** The detector only proposes a root, and `rb-verify` recomputes the damage set and the checks from the log [1]. `rb-verify` does not import our code, and it fails on a wrong key (exit 1) and on a changed byte (exit 2) [2]. The engine and the verifier were both moved to revision 2.2 by one run, so they are not two independent implementations of it, and the independent evidence is the exhaustive checker, which imports neither [3]. `rb-check` still reads the receipt that the system wrote itself [4].

**Sources.** [1] Rippleback_design_and_plan.md, 7.9 item 13. [2] docs/SAMPLE_RECEIPT.md, "It fails when it should". [3] reports/V03.md, section 5; docs/LIMITS.md limit 35. [4] reports/AUDIT-A-build-and-demo.md, A5, item 9.

### 14. You tuned on the faults.

**Answer.** The abstract promises faults written by a teammate who did not build the monitor, and today that promise is not met [1]. The 16 simulated families were written by a coding agent, and no held-out family exists yet, although the loader for a private set is built and tested with a sample [2]. The finale's faults are the red team's own [3]. Agnibha's held-out families are due by the dress rehearsal [4].

**Sources.** [1] abstract_draft.txt, Implementation Plan, item 3. [2] reports/W17.md; docs/LIMITS.md limit 26. [3] SEED2026_plan.md, section 1, finale table. [4] CHECKPOINT.md, "What comes next".

---

## B. The weak points the audits raise

### 15. Is the public endpoint the real system?

**Answer.** No, it runs a simulation: scripted agents on a simulated world, with the real closure, fence, repair and receipt code and the real `rb-verify` [1]. `get_system_health` reports `backend: simulation`, and every tool description says so [2]. The real stack in Docker has run 200 invoices as 800 tasks with 0 failed, and eight agents on the real gateway for 1,410 tasks with 0 failed, all with scripted agents and no model [3]. `make cp3` passed all 11 verdicts on the real stack, with agent-only undo leaving 7 wrong records, snapshot restore 50 and Rippleback 0 on forks of one incident, but the public endpoint is not served from the real stack yet [4].

**Sources.** [1] docs/CONNECT.md, opening section. [2] reports/R5a.md, "What judges can do now". [3] reports/R2a.md, "Acceptance results"; reports/R3b.md, addendum, "Real-stack run". [4] docs/finale/evidence/cp3_20261205T175545Z.json; docs/finale/deck.yaml, metric public_backend (healthz shows 20 tools, 5 Dec).

### 16. How fast do you detect a fault, and how many false alarms do you raise?

**Answer.** On the real stack, `make detect` injected F01, F05 and F06 through the real gateway, 20 seeds each, and the monitor detected every one [1]. The alert named the root for F01 and F05, with medians of 0.18 s and 0.91 s from injection to the alert, and for none of the 20 F06 duplicate payments [1]. Containment time and the false-alarm rate are not measured, and our targets are a median under 10 s to identify, containment within 5 s after identification, and under 1 false alarm per 100 clean tasks [2]. The identification time on a simulated receipt equals the fenced time, because the operator named the root [3].

**Sources.** [1] docs/finale/evidence/detect-20261205T163735Z.json; reports/R2b.md, 'make detect'. [2] abstract_draft.txt, Expected Outcomes. [3] docs/CONNECT.md, "Things to know".

### 17. Is the proof of the repair rule complete?

**Answer.** No, the typeset proof in `paper/theory` does not compile and its Theorem 1 is false as printed, because it omits the base-version edge [1]. The current statement is the contract at revision 2.2, the engine, `rb-verify` and the exhaustive check [2]. That check covers every log of 3 events and of 4 events (653,047,115 behaviours at 4 events) with 0 soundness violations and 0 minimality gaps, and it is bounded [3]. The 5-event bound was run at the earlier revision and has not been re-run at 2.2 [4].

**Sources.** [1] reports/AUDIT-B-research-and-paper.md, B2, gap G1; docs/THREAT_MODEL.md section 6. [2] docs/THREAT_MODEL.md section 5. [3] reports/V03.md, section 3. [4] docs/LIMITS.md limit 34.

### 18. Do you repair the smallest possible set of work?

**Answer.** Only at the granularity of the view and inside the checked bounds, where there are 0 minimality gaps at 3 and 4 events at revision 2.2 [1]. Revision 2 over-tainted a task in a 2-event log (finding F1), and revision 2.2 removes that case [2]. We state no minimality beyond the checked bounds and no claim of priority [3].

**Sources.** [1] reports/V03.md, section 3. [2] reports/X12b.md, section 1; reports/V03.md, section 2. [3] reports/AUDIT-B-research-and-paper.md, B3, verdict.

### 19. Can you protect an unmodified open-source app by changing only its MCP endpoint?

**Answer.** Not yet, because the gateway refuses calls that carry no task token, and an unmodified app cannot obtain one [1]. R7a's implicit-task mode, an example external app and A2A mediation are now on main and described in docs/EXTERNAL_APP.md, but R7a has written no report [2]. Until R7a reports, we make no claim about third-party apps [3].

**Sources.** [1] reports/AUDIT-A-build-and-demo.md, R7; docs/LIMITS.md limit 29. [2] docs/EXTERNAL_APP.md; BUILD_RULES_S2.md, ownership table. [3] reports/R7a.md (not yet written).

### 20. Has a language model been tested in the system?

**Answer.** On a held-out set of 15 prompts, written and committed before the run and not tuned on, Amazon Nova 2 Lite got 14 of 15 right on end state, for about US$0.03, and the one miss refused to pay an invoice twice [1]. An earlier smoke test of 5 prompts passed only after the plan check was adjusted on those same prompts, so it is not a result [2]. Both ran in one process, not in containers, and 15 prompts in one run is a small sample [1]. No model has run inside a repair [3].

**Sources.** [1] reports/R3b.md, addendum, "Held-out live check on Nova"; reports/R3b_heldout_nova_run.txt. [2] reports/R3b.md, "Live L1 smoke". [3] docs/LIMITS.md limits 20 and 21.

### 21. Isn't the twin comparison a tautology for scripted agents?

**Answer.** For scripted agents it comes close, because the twin runs the same deterministic programs without the fault, so equality is expected [1]. That is why we do not offer it as evidence about language models [2]. The checks that do not depend on it are the clean-set Merkle roots, the bank reconciliation and the five invariants, each recomputed by `rb-verify` [3].

**Sources.** [1] reports/AUDIT-A-build-and-demo.md, A5, item 9. [2] docs/SAMPLE_RECEIPT.md, check 8. [3] docs/SAMPLE_RECEIPT.md, checks 4, 6 and 7.

### 22. Your campaign reports 1.000. Is that detection?

**Answer.** No, the campaign of 1,600 simulated episodes in 106 s reports repair recall 1.000 and healthy retention 1.000 for 16 families, but it is given the true root [1]. It ran no detector, no container and no real bank [1]. It shows that repair works when the root is right, and it says nothing about finding the root [2].

**Sources.** [1] reports/W17.md, "Campaign 1". [2] docs/LIMITS.md limit 25.

### 23. What is new here, given UndoBench, Janus and TRACE-MAS?

**Answer.** Each ingredient exists elsewhere: provenance graphs and selective containment (Airlock), counterfactual paired trials (UndoBench) and signed hash-chained logs (Janus) [1]. We found the combination of gateway-only, black-box, post-commit, cross-agent repair with a twin oracle and an independent verifier nowhere else, but that audit read abstracts only [2]. We make no claim of priority [2].

**Sources.** [1] reports/AUDIT-B-research-and-paper.md, B3. [2] reports/AUDIT-B-research-and-paper.md, B3 verdict and "NOT CHECKED".

### 24. Who wrote this code, and has it been reviewed?

**Answer.** Coding agents wrote most of the code under our direction, and `docs/AI_USE_LOG.md` lists each run [1]. On 29 Nov every row of that log said that human review was pending, and the history shows one committer identity [2]. The team must update the review status before the finale, and this answer is not final until it does [3].

**Sources.** [1] docs/AI_USE_LOG.md. [2] reports/AUDIT-A-build-and-demo.md, summary and A5, item 12. [3] reports/AUDIT-A-build-and-demo.md, A7, action 11.

### 25. Two judges use the endpoint at once. What happens?

**Answer.** They share one demo world by design, because per-judge sessions are off [1]. After one judge repairs the incident, the next `rollback_agent` for that agent changes nothing until someone calls `reset_demo_data` [2]. We ask for one session at a time and reset when it ends [3].

**Sources.** [1] contracts/ops_mcp.md, OPS-10; docs/LIMITS.md limit 5. [2] reports/R5a.md, "Limits and what is still open". [3] docs/CONNECT.md, section 6.

### 26. What if the endpoint goes down during the finale?

**Answer.** It is one Lightsail VM with no live standby [1]. A reboot brought it back healthy in 53 s, and a snapshot restore took about 2 minutes in the 29 Nov rehearsal [2]. Our fallbacks are a local copy of the simulation and a recorded session, described step by step in the runbook [3].

**Sources.** [1] docs/LIMITS.md limit 9. [2] reports/R5a.md, Deploy; docs/LIMITS.md limit 9. [3] docs/finale/finale_runbook.md.

### 27. What if the model provider is down?

**Answer.** An agent falls back from Nova 2 Lite to Nova Lite and then to scripted mode when the model is unavailable before a task has written anything [1]. With the spend cap at 0 the sealed-prompt path answers a plain `limit_reached` note and scripted agents keep running [1]. The cap-0 refusal was checked in Docker with a fake provider, and the fallback in process [2].

**Sources.** [1] reports/R3b.md, "What was built". [2] reports/R3b.md, acceptance table.

### 28. What about faults that leave nothing in the log?

**Answer.** A fault that makes a task not create a record leaves nothing to taint, so the soundness claim is stated for commission faults [1]. Rule R5 re-checks each redone task's footprint at repair time and adds any task that saw a difference as a root, and the receipt records whether it fired [2]. Without the footprint assumption, no function of the log can be sound [2].

**Sources.** [1] docs/THREAT_MODEL.md section 6; docs/LIMITS.md limit 38. [2] docs/THREAT_MODEL.md, assumption A10.

### 29. Have you tested an adaptive attacker?

**Answer.** Not an adaptive one: in simulation the monitor alerted on all 56 variants of one attack family (a bank-detail change): evasion 0 of 56, Wilson 95% upper bound 6.4%, not adaptive, one family [1]. All 56 were deterministic variants, because the model-driven mutation loop returned no usable variants, and other families were not tried [1]. It does not show robustness to an attacker who adapts to feedback [2].

**Sources.** [1] reports/R7b.md; docs/ATTACKER.md. [2] docs/THREAT_MODEL.md section 3, "Adaptive attacker".

---

## What we do not claim

- That the public endpoint is the real system. It is a simulation.
- That we detect every fault, or that containment time or the false-alarm rate has been measured on the real stack. Detection was measured for F01, F05 and F06 only (`reports/R2b.md`).
- That the end-to-end core proof is more than one fault in one run. `make cp3` passed all 11 verdicts on the real stack, with 7 wrong records left by agent-only undo, 46 by snapshot restore and 0 by Rippleback, in one scenario.
- That the public endpoint runs on the real stack: it is a simulation today. Or that the baselines (simulation) and the stop probes (gateway code in one process, not Docker) measure a live system.
- That a model check of 15 prompts in one run, 14 right, shows how reliable a model is in the network.
- That an email already delivered can be unsent or that money which settled can be recalled. We refund, correct and list open items.
- That a language model's redo is identical byte for byte. Clean records are; redone ones are checked by invariants.
- That the 16 fault families were written by someone who did not build the monitor. A held-out set is still to come.
- That the repair rule is proved for all logs. It is checked exhaustively up to 3 and 4 events, and the typeset proof is being rewritten.
- That the engine and the verifier are independent implementations of revision 2.2.
- That the receipt's witness is a separate party. Today it is the simulation's own key.
- That we protect an unmodified third-party app. That depends on R7a.
- That the monitor resists an adaptive attacker or fault families other than the bank-detail change. The 56 variants tested were one family, in simulation, and none adapted to feedback.
- That we are the only group on this problem, or have priority over Airlock, GoEX, UndoBench, Janus or intrusion-recovery work.
