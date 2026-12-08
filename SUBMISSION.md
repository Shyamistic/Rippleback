# Rippleback: SEED Hackathon 2026 final submission

Team Ship of Theseus (Shyam Sharma, Agnibha Paul), sub-theme The Kill Switch. Deadline: Tue 8 Dec 2026, 18:00 IST.
Rippleback is a gateway that records what every agent in a network read and changed, so that when one agent
goes wrong it repairs exactly the damage that spread from it, leaves healthy work alone, and gives a receipt a
separate program checks.

## What we submit

| Item | Where |
|---|---|
| GitHub | <https://github.com/Shyamistic/Rippleback> (public; collaborator Seed-Tech-New-SetUp, tech@seedglobaleducation.com) |
| Endpoint | `https://rippleback-35-154-156-136.sslip.io/mcp`: Streamable HTTP, no key, no login |
| MCP config file | [`mcp/mcp.json`](mcp/mcp.json). Also [Claude Desktop](mcp/claude_desktop/claude_desktop_config.json), [VS Code](mcp/vscode/mcp.json), [Cursor](mcp/cursor/mcp.json), and steps for Claude.ai and ChatGPT in [mcp/README.md](mcp/README.md) |
| Pitch deck (8 slides) | [`docs/finale/pitch_deck.pptx`](docs/finale/pitch_deck.pptx), built from `docs/finale/deck.yaml` by `python docs/finale/build_deck.py`. The long deck for questions is [`docs/finale/deck_full.pptx`](docs/finale/deck_full.pptx) |
| Demo video (optional, 3 minutes) | Script: [docs/finale/video_script.md](docs/finale/video_script.md). Link: <https://youtu.be/gRY_zQx-uoE> |
| For judges and their AI agents | [docs/JUDGE_GUIDE.md](docs/JUDGE_GUIDE.md) |

## Evidence (open these first)

| Claim | File | What it ran on |
|---|---|---|
| One fault, repaired and verified; B1 7, B2 50, Rippleback 0 wrong records | [cp3 output](docs/finale/evidence/cp3_20261205T175545Z.json) | Real stack in Docker |
| Detection: F01, F05, F06, 20 seeds each | [detect output](docs/finale/evidence/detect-20261205T163735Z.json) | Real stack in Docker |
| Seven baselines and a negative control, 1,600 runs | [docs/BASELINES.md](docs/BASELINES.md), [summary](docs/baselines_campaign1_summary.json) | Simulation, true root given |
| 500 stop probes | [docs/STOP_PROBES.md](docs/STOP_PROBES.md), [results](docs/stop_probes_500.json) | Real gateway code, one process |
| A receipt and its `rb-verify` report | [docs/SAMPLE_RECEIPT.md](docs/SAMPLE_RECEIPT.md) | Simulation bundle, real `rb-verify` |
| The witness against rewritten history | [docs/WITNESS.md](docs/WITNESS.md) | Real ledger and witness container, fixture events |
| The damage-set rule, checked on every small log | `paper/e4x/SUMMARY.md` | Exhaustive enumeration |
| Recorded unscripted sessions (a Strands agent on Nova as MCP client), 30 held-out prompts, a 3-session load test, a 60-minute soak, every failed attempt | [docs/evidence/README.md](docs/evidence/README.md) indexes each file, when it ran and on what | The public endpoint, backend `gateway`, build before R15 (7 to 8 Dec). Results include failures: 17 of 30 prompts, 1 of 3 concurrent sessions, 0 of 12 soak rounds |
| Held-out red-team (30 attacks, written before the run): rules only 11 detected, 7 contained; with the Nova 2 Lite reviewer 26 detected, 26 contained; 30 of 30 repaired with `rb-verify` passing; 0 of 20 false alarms | [docs/REDTEAM.md](docs/REDTEAM.md), `reports/R13d.md`; numbers and intervals in [docs/finale/FACTS.md](docs/finale/FACTS.md) section 11 | In process on the simulation World with the real gateway, monitor and repair code; not Docker, not the public stack |
| Check a receipt on your own machine | `scripts/verify_public.ps1` or `scripts/verify_public.sh`: pulls the bundle the server checked (`verify_receipt` with `include_bundle`, OPS-26) and runs `rb-verify` locally. Steps in [docs/JUDGE_GUIDE.md](docs/JUDGE_GUIDE.md) | Run on the public endpoint on 8 Dec at about 14:55 IST after the final redeploy: incident `rollback-vendor-master-16`, a bundle of 256 events, `rb-verify` exit 0 with 7 checks passing and the twin check skipped |

The config file holds exactly this:

```json
{"mcpServers": {"rippleback": {"type": "http", "url": "https://rippleback-35-154-156-136.sslip.io/mcp"}}}
```

`python mcp/check_endpoint.py` checks the live URL with the MCP Inspector CLI and the Python SDK in both
protocol eras, with read-only calls only. The result of the last run is in [mcp/MCP_CHECK.md](mcp/MCP_CHECK.md).
`tests/test_mcp_configs.py` fails when a config or a guide names another URL.

## Reproduce the core proof

`make cp3` (Windows: `.\make.ps1 cp3`) needs Docker, Python 3.13 and about 4 GB of free RAM. It starts the real
stack (PostgreSQL, the gateway, the effects server, agent containers), runs 200 clean invoices, injects one
fault (F05, a forged bank-detail change), and checks 11 verdicts: the monitor's alert names the root, the fence
survives a gateway restart, the repair finishes, `rb-verify` exits 0, the repaired state equals the fault-free
twin on every record, and agent-only undo (B1) and snapshot restore (B2) are executed on forks and scored.
Result of the run of 5 Dec on the final main (the run of 4 Dec had B2 at 46), with the file that holds it ([docs/finale/evidence/cp3_20261205T175545Z.json](docs/finale/evidence/cp3_20261205T175545Z.json)):
11 of 11 verdicts pass; damage set 6, 3 records restored, 2 tasks redone, 0 open items; wrong records left:
B1 7, B2 50, Rippleback 0. Without Docker: `.\make.ps1 check` runs the unit, property and verifier tests and the
quick exhaustive check of the damage-set rule.

## Status: what is real stack and what is simulation

| Part | What it ran on |
|---|---|
| `make cp3` (above), 200 invoices and 800 tasks with 0 failed, a ledger of 19,600 events, eight agents with 1,410 tasks and 0 failed | The real stack in Docker. The bank and the mail are mocks. Agents in these runs are scripted: no model call |
| `make detect`: F01, F05 and F06, 20 seeds each, all detected; root named for F01 (median 0.18 s) and F05 (0.91 s), not for F06 | The real stack in Docker, through the real gateway ([evidence](docs/finale/evidence/detect-20261205T163735Z.json)) |
| 21 of 30 prompts of any kind right on end state (the finance-only check is 14 of 15) | Live Amazon Nova 2 Lite, real gateway, store and proxy in one process, not Docker |
| Baselines B1 to B7 and the negative control, 1,600 runs: Rippleback recall 1.000, retention 1.000, 2.5 tasks redone; negative control recall 0.101 | Simulation, given the true root. Not detection |
| 500 stop probes, run three times: 0 violations in all four classes after the `timeout_zombie` fix (23 before it) | Real gateway code in one process, not Docker |
| Witness: an honest bundle passes `rb-verify --witness`, an edit after a checkpoint fails | Real PostgreSQL ledger and witness container, fixture events |
| Exhaustive check of the damage-set rule: 0 soundness violations on every log of three and four events | Enumeration at revision 2.2; the five-event bound is not re-run |
| The public endpoint today | The real stack (`get_system_health.backend` says `gateway`): 30 tools, ten agents in containers on Amazon Nova (approver, assistant, inbox, matcher, orchestrator, payments, reconciler, reconciler-reporter, reporter, vendor-master), PostgreSQL ledger, monitor and repair service, a mock bank and mock mail, on one 8 GB Lightsail instance (`c_xlarge_1_1`, 4 vCPU; the 4 GB instance ran out of burst CPU on 7 Dec). Final redeploy of main on 8 Dec 14:43 IST with the Nova 2 Lite reviewer on (300 cents), caps 800 cents in all and 20 cents a task; the demo driver passed 38 of 38 steps in both protocol eras on the public URL after it. Judges may reset the shared world freely; a reset is refused only while another live session has open work, and a session expires after 10 idle minutes. |
| Red-team Phase 1 (R13): 12 of 44 dev attacks detected and contained, 39 of 44 repaired with rb-verify passing | A development set, in process on the simulation World with the real gateway, monitor and repair code, not Docker. Not a held-out result (`reports/R13-phase1-results.md`) |
| An unmodified Strands app, the attacker (56 of 56 variants of one family flagged), console v1 | Simulation World |

Not run on the build after R15: the 30 held-out prompts, the AI sessions, the load test and the soak (they ran on the build before it; `docs/evidence/README.md`). Not confirmed: that the reviewer's verdict shows in `get_alerts` on the public stack (the gateway called Nova 2 Lite during the check; the alerts listed only rule detectors). Not measured: containment time on the real stack. F06 (duplicate payment) is detected but its alert names no root. Not claimed: that we
detect every fault, unsend an email or recall settled money. Details: [docs/LIMITS.md](docs/LIMITS.md).

## Checklist for the team (not done by the repository)

- [ ] Add **Seed-Tech-New-SetUp** (tech@seedglobaleducation.com) as a collaborator: GitHub, Shyamistic/Rippleback,
      Settings, Collaborators, Add people. Keep the repository public.
- [ ] Open the endpoint from Claude or ChatGPT once ([mcp/README.md](mcp/README.md)) and run the three prompts on slide 7.
- [ ] Record the 3-minute video from [docs/finale/video_script.md](docs/finale/video_script.md), upload it, and put its link in the table above.
- [ ] Open `docs/finale/pitch_deck.pptx` in PowerPoint, check each slide and the speaker notes, and export a PDF if the form asks.
- [ ] Fill SEED's form before **Tue 8 Dec, 18:00 IST** with: the GitHub link, `pitch_deck.pptx`, `mcp/mcp.json`, the video link.
- [ ] Keep the laptop on, plugged in and signed in to Kiro until the form is submitted. No deploys on 9 Dec.
