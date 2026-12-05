# Mentor call brief (one page)

State: 3 Dec 2026, draft 1. SEED: book the call, attend it, and bring the build; a team that misses it is
disqualified. Thirty minutes to pressure-test the build while there is still time to change it
(`SEED_rules_2026-11-27_submission_and_mcp.md`, rule 4).

## Open with this, in 30 seconds

Rippleback is a gateway that follows one agent's mistake into the work of the agents that used it, repairs
only that work, and issues a receipt that a separate program checks. The public endpoint is a
**simulation**: scripted agents, with the real repair code. Detection on the real stack is not measured yet
(`reports/R2b.md` is not written yet).

What has run on the real stack in Docker: 200 invoices, 800 tasks, 0 failed, a ledger of 19,600 events that
verifies, 0 monitor alerts (`reports/R2a.md`); eight agents on the real gateway, 1,410 tasks, 0 failed; a
held-out check of a live model, 14 of 15 prompts right on end state, written before the run and not tuned on
(`reports/R3b.md`). The end-to-end core proof, `make cp3`, passed all 11 verdicts on the real stack
(tag `cp3-core-proof`). Monitor against an attacker, in simulation: it alerted on all 56 variants of one attack family
(a bank-detail change), not adaptive (`reports/R7b.md`).

## What to show in five minutes

| Time | Show | Source |
|---|---|---|
| 0:00 to 1:00 | Connect their own assistant, or Inspector, to the endpoint. No key. `tools/list` returns 20 tools. | `docs/CONNECT.md` |
| 1:00 to 3:00 | `reset_demo_data`, `rollback_agent` `{"agent_id": "vendor-master"}`, `get_job` to `awaiting_approval` (17 objects in the damage set), `approve_repair`, `execute_repair`. | `docs/CONNECT.md`, section 6 |
| 3:00 to 4:00 | `get_receipt`, then `verify_receipt`: 8 of 8 checks pass, by `rb-verify`, a program that does not import our code. | `docs/SAMPLE_RECEIPT.md` |
| 4:00 to 4:30 | `rollback_agent` with `mode` `agent_only`: 4 wrong records stay. | `docs/CONNECT.md`, step 18 |
| 4:30 to 5:00 | What is not done: the slide "What we do not claim". | `docs/finale/qa.md` |

## Ask these four before anything else

1. **How does the red team inject faults?** Through which surface: a document or email into our intake,
   a message from an outside party, an edit to an agent's prompt or tools, or a direct connection attempt?
   Do they use our MCP endpoint, or their own access? Do we see the fault at onset, or only its effects?
   Are the three faults chosen from a library, written on the day, or adapted to our network?
2. **What is the sealed-prompt format?** Plain text or files? How long? From which domains? How are
   they delivered: through an MCP tool such as our `submit_task` (not served yet), or by SEED running them
   itself? Whose model and keys run the agents?
3. **What is the judging environment?** Do judges connect their assistant to our public endpoint, or do we
   run the network on a machine in the room? Which assistant? Which network, and can we use our own
   hotspot? Is there one session at a time, or several at once (our demo world is shared)? Who holds the
   stopwatch, and how is "every change put right" checked: from the world's state, or from our receipt?
4. **What does the checkpoint need?** The format, the date and the channel. What did SEED expect on 2 Dec,
   and is a late package still read? Does the Google Form take the deck, the video and a document?

## Then, if time allows

- When does the Google Form arrive, and may the held-out fault repository stay private until the finale? Get
  the answer in writing.
- Do SEED's cloud credits apply to our AWS account?
- Is a hold window on outbound payments and email acceptable in the finale environment?
- Will the mentor connect their own assistant to the endpoint and try to break it? Ask for the one thing they
  would cut.

## After the call

Write the answers in `reports/` and send the team the changes to `finale_runbook.md`, `qa.md` and
`rehearsal_checklist.md` the same day. The audit's email to SEED (`reports/SEED-email-draft.md`) carries the
same questions in writing.
