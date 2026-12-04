# 3-minute video script

State: 3 Dec 2026, draft 1. Recording is the team's job and is planned for Mon 7 Dec on the frozen
build (`reports/AUDIT-A-build-and-demo.md`, A2.4). Upload it to SEED's Google Form as one labelled entry,
"3-minute demo video", on the day the form arrives (`SEED_rules_2026-11-27_submission_and_mcp.md`, rule 2).

**What it shows.** The Kill Switch loop on the public endpoint: a bad bank-account change, the damage
set, the repair, the receipt and its independent check, and the naive undo for comparison.

**What it must say.** The endpoint runs a **simulation**. The video says so in the voice-over and in a
caption that stays on screen from shot 4 to the end. Numbers come from `deck.yaml`.

Length: 3:00 exactly. Voice-over: about 140 words per minute, 420 words in all.

## 1. Timeline, voice-over and on-screen action

| # | Time | On screen | Voice-over |
|---|---|---|---|
| 1 | 0:00 to 0:20 | Slide "One bad invoice": four icons in a row (invoice, bank account, payment, report). A counter of good invoices beside them. | A small business lets eight agents run its finance work. A hidden line in one invoice changes a vendor's bank account. The payments agent pays that account. The reconciler books the payment. The owner gets a false report. Meanwhile, two hundred other invoices were handled correctly. |
| 2 | 0:20 to 0:45 | Slide "Undoing the faulty agent is not enough": two panels, "undo one agent: wrong records stay" and "restore a snapshot: good work lost". | Stop the faulty agent and undo its changes, and the payments and the books built on them stay wrong. Restore everything from a snapshot, and you throw away the good work of every healthy agent. Rippleback repairs only the damaged work, and leaves the rest alone. |
| 3 | 0:45 to 1:05 | Slide "How a repair works": root, damage set, fence, repair, receipt, one arrow after another. | Rippleback is a gateway. It records what every agent read and changed. When a fault is named, it follows the damage to every record, task and payment that depended on it. It fences that work off, repairs it, and writes a receipt that a separate program can check. |
| 4 | 1:05 to 1:20 | Terminal, large font. Command: `npx -y @modelcontextprotocol/inspector --cli https://rippleback-35-154-156-136.sslip.io/mcp --transport http --method tools/list`. Caption bar appears and stays: "SIMULATION: scripted agents, simulated world, real repair code". | This is our public endpoint. No key, no login. It serves 20 tools. It runs a simulation: scripted agents on a simulated world, with the real repair code. |
| 5 | 1:20 to 2:05 | Same terminal. Calls in order (see the shot list): `reset_demo_data`, `rollback_agent` with `agent_id` `vendor-master`, `get_job` until `awaiting_approval`, `get_damage_graph` with the `incident_id`, `approve_repair`, `execute_repair`, `get_job` until `done`. Highlight `damage_set: 17`, then `effects_compensated: 2`, `open_items: 0`. | I ask it to roll back vendor-master. It finds 17 affected objects: the bad bank account, three payments, three ledger entries, and the tasks that used them. Two payouts had already left the bank, so it asks me to approve two refunds. A held payout is cancelled, six tasks are redone, and everything else is left alone. I approve, and it executes. |
| 6 | 2:05 to 2:30 | `get_receipt`, scrolling to the clean-set Merkle roots (same before and after). Then `verify_receipt`: the table of 8 checks, all `pass`. | The receipt lists what was restored, refunded and redone, and shows that 17 untouched records have exactly the same hash as before. A separate program, rb-verify, recomputes it from the log. 8 of 8 checks pass, and it fails if a single byte is changed. |
| 7 | 2:30 to 2:45 | `reset_demo_data`, then `rollback_agent` with `mode` `agent_only`, then `get_job`. Highlight `wrong_records_left: 4` and the four keys. | Now the same fault, with the naive undo of only the faulty agent. Four records stay wrong. |
| 8 | 2:45 to 3:00 | Slide "What we do not claim" for five seconds, then slide "Connect your own assistant" with the endpoint and the GitHub URL, https://github.com/Shyamistic/Rippleback. | Today the endpoint is a simulation, and detection speed on the real stack is not yet measured. Everything we show says what it ran on. Connect your own assistant and try to break it. The endpoint and the code are on screen. |

Word budget check: shots 1 to 8 carry about 45, 50, 55, 35, 85, 65, 20 and 45 words, 400 in all. If a
take runs long, cut the second sentence of shot 3, then the "What we do not claim" slide in shot 8.

## 2. Shot list for recording

Record each shot as a separate clip, so a failed call can be re-shot without redoing the rest.

| Clip | Capture | Length | Notes |
|---|---|---|---|
| A (shots 1 to 3) | Slides from `docs/finale/deck.pptx` (slides 2, 3, 5), full screen | 65 s | Voice-over recorded over still slides. |
| B (shot 4) | Terminal: `tools/list` through the Inspector CLI | 15 s | Pre-type the command; the CLI takes 10 to 25 s to start, so cut the wait. |
| C (shot 5) | Terminal: the seven calls | 45 s on screen, about 4 min raw | Each `npx` call takes 10 to 25 s. Record raw, then jump-cut the waits. `get_job` needs 2 to 4 s of real polling. Keep the `job_id` visible when it is passed on. |
| D (shot 6) | Terminal: `get_receipt`, `verify_receipt` | 25 s | Zoom on the checks table. |
| E (shot 7) | Terminal: `reset_demo_data`, `rollback_agent` `agent_only`, `get_job` | 15 s | Show the four wrong keys: `payment:PMT-INV1`, `payment:PMT-INV2`, `payment:PMT-INV3`, `vendor_bank_account:VBA-V1`. |
| F (shot 8) | Slides, closing | 15 s | |

The exact calls and the numbers to expect are in `docs/CONNECT.md`, section 6, steps 2, 3, 7 to 14, 17 and
18. They were run in both protocol eras on the public URL (`reports/R5a.md`, 16 of 16 checks each). The
calls change the shared world, so record when nobody else is using it, and finish with `reset_demo_data`.

**Capture path.** Record from the Inspector CLI, because it is the path we have tested on the public URL.
A Claude session is a better picture, but no Claude or ChatGPT session has run against the endpoint
(`docs/CONNECT.md`). Record that version only after one full session has passed unscripted, and keep
the CLI version as the safe cut.

**Pre-flight, 30 minutes before recording.** `curl https://rippleback-35-154-156-136.sslip.io/healthz` returns
200 with `"tools":20`. `get_system_health` shows `backend: simulation`. Run `reset_demo_data` and wait for
`done`. Close other windows, turn off notifications, and set the terminal font to at least 20 pt.

## 3. Recorded-fallback plan

The video also serves as the fallback if the endpoint or the network fails during the finale.

1. **Record twice.** The 3-minute cut for the Google Form, and the uncut full session (about 5 minutes)
   that also shows the `agent_only` run and `rb-verify` on `docs/sample/bundle.zip`, run offline.
2. **Freeze before recording.** Record on the frozen build after the code freeze (6 Dec, 18:00), and again if any
   later deploy changes a tool's output.
3. **Copies.** Keep the files on both laptops, on a USB stick and in one cloud folder. Check that each plays
   without network access.
4. **Play it.** If the live loop fails during a presentation, say that the endpoint did not answer, play the
   3-minute cut, then run `rb-verify` on `docs/sample/bundle.zip` on the local machine so the judges still
   see a receipt verified offline. The commands are in `docs/SAMPLE_RECEIPT.md`.
5. **Do not hide it.** Say which part was recorded, and when.

## 4. Swap-ins when R2b reports

Nothing below is shot until `reports/R2b.md` backs it. Each line replaces or adds to the shot named.

| After | Add | Source needed |
|---|---|---|
| Shot 5 | A 15 s cut of `make cp3`: one fault from detection to a verified receipt on the real stack, with the alert naming the root. Voice-over: "On the real stack, all 11 checks of the core proof passed on 3 December." Add the time to identify only when it is backed (PENDING). | `reports/R2b.md`, cp3 result (PENDING MERGE) and time to identify (PENDING) |
| Shot 7 | Replace the simulated count with the executed counts of B1 and B2 on forks of the real stack: 7 and 46 wrong records. | `reports/R2b.md`, B1 and B2 wrong records (PENDING MERGE) |
| Shot 8 | Replace "not yet measured" with the measured detection rate and containment time, if and only if all are backed. | `reports/R2b.md` (PENDING) |

## 5. Checks before upload

- The word "simulation" is spoken in shot 4 and shot 8 and shown on screen from shot 4.
- No spoken number is missing from `deck.yaml` (17, 8 of 8, 4 wrong records, 20 tools, the 200 invoices).
- The endpoint and GitHub URLs are on screen at the end, readable at 720p.
- Run time is 3:00 or less. The Google Form entry is labelled "3-minute demo video".
