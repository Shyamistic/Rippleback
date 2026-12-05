# 3-minute video script
State: 6 Dec 2026, draft 2. It follows the 8-slide pitch deck (`docs/finale/pitch_deck.pptx`, built from
`deck.yaml`). Recording is the team's job, planned for Mon 7 Dec or Tue 8 Dec on the frozen build, and the
upload goes in with the form by Tue 8 Dec, 18:00 IST (`SUBMISSION.md`).

**What it shows.** The problem, why the obvious fixes fail, the loop on the real stack with the executed
comparison (7 against 46 against 0 wrong records), the evidence in one slide, and a short live run on the
public endpoint with a judge's view of it.
**What it must say.** The live part of the endpoint runs a **simulation** today. The video says so in the
voice-over and in a caption that stays on screen from shot 6 to the end. The real-stack part (shot 4) says
that it ran on the real stack in Docker, with the bank and mail mocked. Numbers come from `deck.yaml`.
Length: 3:00 or less. Voice-over: about 140 words per minute, about 420 words in all.
## 1. Timeline, voice-over and on-screen action
| # | Time | On screen | Voice-over |
|---|---|---|---|
| 1 | 0:00 to 0:20 | Deck slide 1, "One bad invoice, and the damage spreads". | A small business lets eight agents run its finance work. A hidden line in one invoice changes a vendor's bank account. The payments agent pays that account, the books record it, and the owner gets a false report. Meanwhile two hundred other invoices were handled correctly. |
| 2 | 0:20 to 0:35 | Slide 2, "Stopping the agent or restoring a backup does not fix it". | Stop the agent and undo its changes, and the payment and the books built on them stay wrong. Restore a backup, and every healthy change since the snapshot is thrown away. |
| 3 | 0:35 to 0:50 | Slide 3, the diagram, one box lit at a time. | Rippleback is a gateway. It records what every agent read and changed. When a fault is named it follows the damage, fences it off, repairs only that, and writes a receipt a separate program can check. |
| 4 | 0:50 to 1:20 | Slide 4, the table. Then the terminal output of `make cp3` (the 11 verdicts) for 5 seconds. | This ran on the real stack in Docker: a real database, the real gateway, agents in containers. The bank and the mail are mocks. One fault was injected. The monitor named the root, the repair finished, and the verifier passed. On forks of the same incident, undoing only the faulty agent leaves 7 wrong records, restoring a snapshot leaves 46, and Rippleback leaves none. |
| 5 | 1:20 to 1:40 | Slide 5, the evidence list. | Across sixteen hundred simulated runs, a random restore reaches recall 0.1, and Rippleback reaches 1. We also ran 500 stop probes, a witness against rewritten history, and an exhaustive check of the rule. On the real stack the monitor detected every fault we injected, twenty seeds each, and named the root for two of the three families. |
| 6 | 1:40 to 2:25 | Terminal, large font. Command: `npx -y @modelcontextprotocol/inspector --cli https://rippleback-35-154-156-136.sslip.io/mcp --transport http --method tools/list`. Caption bar appears and stays: "SIMULATION: scripted agents, simulated world, real repair code". Then calls: `reset_demo_data`, `rollback_agent` with `agent_id` `vendor-master`, `get_job`, `approve_repair`, `execute_repair`, `verify_receipt`. | This is our public endpoint, no key and no login. It serves 20 tools and runs a simulation. I roll back vendor-master. It finds 17 affected objects and asks me to approve two refunds. I approve, it repairs, and the independent verifier passes 8 of 8 checks. The naive undo of the same fault leaves 4 records wrong. |
| 7 | 2:25 to 2:45 | Slide 7, "Try it yourself", with the three prompts. | Connect your own assistant with the config file in the repository, and paste one of these prompts. Everything is in the judge guide. |
| 8 | 2:45 to 3:00 | Slide 8, then the endpoint and https://github.com/Shyamistic/Rippleback on screen. | The public endpoint is a simulation today, and containment time on the real stack is not yet measured. Everything we show says what it ran on. Connect your own assistant and try to break it. |
Word budget: shots 1 to 8 carry about 55, 30, 35, 80, 45, 90, 30 and 35 words, about 400 in all. If a take
runs long, cut shot 5, then the second sentence of shot 3.
## 2. Shot list for recording
Record each shot as a separate clip, so a failed call can be re-shot without redoing the rest.
| Clip | Capture | Length | Notes |
|---|---|---|---|
| A (shots 1 to 3, 5, 7, 8) | Slides from `docs/finale/pitch_deck.pptx`, full screen | 150 s | Voice-over recorded over still slides. |
| B (shot 4) | Slide 4, then `make cp3` output from `docs/finale/evidence/cp3_20261204T172958Z.json` or a fresh run | 30 s | The file holds the verdicts and the B1 and B2 counts. Do not re-run `make cp3` while recording: it needs Docker and about 4 GB of free memory. |
| C (shot 6) | Terminal: `tools/list`, then the six calls | 45 s on screen, about 4 min raw | Each `npx` call takes 10 to 25 s. Record raw, then jump-cut the waits. `get_job` needs 2 to 4 s of real polling. Keep the `job_id` visible when it is passed on. |
The exact calls and the numbers to expect are in `docs/CONNECT.md`, section 6, steps 2, 3, 7 to 14, 17 and
18. They were run in both protocol eras on the public URL (`reports/R5a.md`, 16 of 16 checks each). The calls
change the shared world, so record when nobody else is using it, and finish with `reset_demo_data`.
**Capture path.** Record from the Inspector CLI, because it is the path we have tested on the public URL. A
Claude session is a better picture, but no Claude or ChatGPT session has run against the endpoint
(`docs/CONNECT.md`). Record that version only after one full session has passed unscripted, and keep the CLI
version as the safe cut.
**Pre-flight, 30 minutes before recording.** `curl https://rippleback-35-154-156-136.sslip.io/healthz` returns
200. `get_system_health` shows `backend` as `simulation` (if it says `gateway`, the public endpoint has been
switched to the real stack: re-read `docs/JUDGE_GUIDE.md`, drop the word "simulation" from shot 6 and the
caption, and say "real stack"). Run `reset_demo_data` and wait for `done`. Close other windows, turn off
notifications, and set the terminal font to at least 20 pt.
## 3. Recorded-fallback plan
The video also serves as the fallback if the endpoint or the network fails during the finale.
1. **Record twice.** The 3-minute cut for the form, and the uncut full session (about 5 minutes) that also
   shows `rb-verify` on `docs/sample/bundle.zip`, run offline.
2. **Freeze before recording.** Record on the frozen build (code freeze Mon 7 Dec, 23:59 IST), and again if any
   later deploy changes a tool's output.
3. **Copies.** Keep the files on both laptops, on a USB stick and in one cloud folder. Check that each plays
   without network access.
4. **Play it.** If the live loop fails during a presentation, say that the endpoint did not answer, play the
   3-minute cut, then run `rb-verify` on `docs/sample/bundle.zip` on the local machine so the judges still see a
   receipt verified offline. The commands are in `docs/SAMPLE_RECEIPT.md`.
5. **Do not hide it.** Say which part was recorded, and when.
## 4. Swap-ins when more is backed
Nothing below is shot until a report backs it.
| After | Add | Source needed |
|---|---|---|
| Shot 5 | Containment time on the real stack, when it is measured. | `reports/R2b.md`, then `deck.yaml` and the decks rebuilt |
| Shot 6 | If the public endpoint is switched to the real stack, record the real-stack loop with `submit_task`, `inject_fault`, `get_alerts` and `quarantine_agent`, and remove the word "simulation" from shot 6. | `reports/R5b.md`, `docs/JUDGE_GUIDE.md` |
## 5. Checks before upload
- The word "simulation" is spoken in shot 6 and shot 8 and shown on screen from shot 6.
- No spoken number is missing from `deck.yaml` (200 invoices, 7, 46 and 0 wrong records, 17, 8 of 8, 4 wrong
  records, 20 tools, 500 probes, 1,600 runs).
- The endpoint and GitHub URLs are on screen at the end, readable at 720p.
- Run time is 3:00 or less. The form entry is labelled "3-minute demo video".
