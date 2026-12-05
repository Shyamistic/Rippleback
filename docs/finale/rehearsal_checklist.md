# Rehearsal checklist

State: 3 Dec 2026, draft 1. Dates are the team's plan (`reports/AUDIT-A-build-and-demo.md`, A2.4), except
the finale on 9 Dec, which is SEED's: code freeze Sun 6 Dec 18:00; record the video and a backup session
Mon 7 Dec; **dress rehearsal Tue 8 Dec**; finale Wed 9 Dec. Tick each box only after you have done the
thing, not after you have decided to.

## 1. SEED's four requirements (`SEED_rules_2026-11-27_submission_and_mcp.md`)

- [ ] The endpoint answers from a phone on mobile data, with no login, key or token, and `tools/list` shows the tools in `docs/TOOLS.md`.
- [ ] Slides, document and video are ready in the form SEED's Google Form asks for. One entry per item, each labelled ("pitch deck", "3-minute demo video").
- [ ] Every repository is shared with tech@seedglobaleducation.com, and the link is sent. Public: send the link. Private: add the collaborator, then send the link.
- [ ] The mentor call is booked and attended. Missing it disqualifies the team. Use `mentor_call.md`.

## 2. Before 8 Dec

- [ ] `.\make.ps1 check` passes on the frozen commit, and its commit id is written here: ______
- [ ] `python docs\finale\build_deck.py` rebuilds `pitch_deck.pptx` and `deck_full.pptx` with no error, and `deck.yaml` carries every value `reports/R2b.md` now backs.
- [ ] Every number in `qa.md` and `video_script.md` still matches `deck.yaml`.
- [ ] The video and the uncut backup session are recorded on the frozen build (`video_script.md`, section 3).
- [ ] An outsider who has not read `rippleback/monitor/` has written faults and run the 30 minutes against the system at least once. (`SEED2026_plan.md`, "Finale preparation".)
- [ ] Agnibha's held-out fault families exist, or the team has agreed to say that they do not (`qa.md`, item 14).
- [ ] The team has filled in the review status in `docs/AI_USE_LOG.md`, or changed the answer in `qa.md`, item 24.
- [ ] A Claude and a ChatGPT session have each run the full loop once on the public URL (`docs/CONNECT.md`, sections 4 and 5). Neither has run yet.

## 3. The 8 Dec dress rehearsal

Run it on the finale machine, on the finale network if SEED allows it, at the finale hour.

- [ ] Run `finale_runbook.md` from 0:00 to 30:00 with the stopwatch running, in the mode chosen (S or R). Write the real time of each block next to the plan.
- [ ] Each seat does its job: driver, narrator, watcher. Write who held which seat: ______
- [ ] Use faults written by someone outside the team. Record each one in section 6 of the runbook.
- [ ] Trigger each fallback once: the endpoint down (turn the hotspot on and unplug the cable), the model down (set the spend cap to 0 in Mode R), and one fault the monitor misses.
- [ ] Answer every question in `qa.md` aloud, each person once. Mark every question that took more than four sentences.
- [ ] Play the recorded 3-minute video from the backup laptop with the network off.
- [ ] Write down what failed, fix only what is not a deploy (see section 8), and run the failed block again.
- [ ] **No deploys on 8 Dec.** If the rehearsal finds a bug that needs a deploy, take the snapshot before it (section 7), decide as a team, and re-record the video if any output changed.

## 4. The backup laptop

- [ ] A second laptop, charged, with its charger, in the same bag.
- [ ] `git clone` of the repository at the frozen commit, `.\make.ps1 setup` done, `verify\.venv` present, and `rb-verify` runs on `docs\sample\bundle.zip` with exit 0.
- [ ] Node 20 or later installed, and `npx -y @modelcontextprotocol/inspector --cli <endpoint> --transport http --method tools/list` returns the tools (the packages are cached by one earlier run).
- [ ] `pitch_deck.pptx`, the video, the backup session and the deck's source `deck.yaml` copied to it.
- [ ] The local simulation host starts on it: `$env:RB_CONTROL_TOKEN='local-demo-token'; .\.venv\Scripts\python.exe -m rippleback.repair.host --port 18571`.
- [ ] Logged in to the same accounts as the main laptop (section 6), with notifications off.

## 5. The hotspot

- [ ] A phone hotspot with enough data for two laptops for two hours, and a second phone as a spare.
- [ ] `curl https://rippleback-35-154-156-136.sslip.io/healthz` returns 200 from both laptops over the hotspot.
- [ ] The Inspector call and the video work over the hotspot.
- [ ] The hotspot name and password are written on paper in the bag, not in the repository.

## 6. Accounts and logins

Write who holds each one and tick when it has been used in the last 24 hours. Never write a password or key
here, and never commit one (`BUILD_RULES_S2.md`, "Secrets and cloud").

| Account | Used for | Held by | Logged in on both laptops | Notes |
|---|---|---|---|---|
| GitHub (Shyamistic/Rippleback) | The repository, shared with tech@seedglobaleducation.com | | [ ] | Check that the commit author address is on the account. |
| AWS console and CLI profile `rippleback`, region ap-south-1 | Lightsail VM `rippleback-primary`, snapshots, firewall | | [ ] | Scoped identity, not the root key. Port 22 stays closed until a deploy or a restart. |
| Amazon Bedrock | The model in Mode R | | [ ] | Cap and model access checked; key file `deploy\.env` is not in the repository. |
| Claude (custom connector) | A session on the endpoint | | [ ] | The plan must allow custom connectors. |
| ChatGPT (custom MCP server) | A session on the endpoint | | [ ] | The plan must allow it; web, not mobile. |
| UptimeRobot | Alert if `/healthz` fails | | [ ] | `deploy/RUNBOOK.md`, section 3. |
| Google account for SEED's form | Uploads | | [ ] | |
| Docker Desktop | The local copy and the boundary check | | [ ] | Not needed in Mode S. |
| Phone hotspot | Network | | [ ] | |

## 7. A snapshot before any deploy

Before any `ssh-deploy.ps1` run, any restart that changes the build, or any change to the VM:

- [ ] Open port 22 to the current /32 only. (`deploy/RUNBOOK.md`, section 1.)
- [ ] Take a snapshot and wait for `available`. R5a used the name pattern `rippleback-primary-snapshot-<UTC yyyyMMddHHmm>`, for example `rippleback-primary-snapshot-202612011205`. In PowerShell set `$env:AWS_PAGER=''` and pipe `$null` into `aws`, or it hangs.
- [ ] Write the snapshot name and time here before the deploy: ______
- [ ] Deploy, then check `/healthz` (200, the tools count), `tools/list` in both protocol eras, and `get_system_health.backend`.
- [ ] Close port 22 again.
- [ ] If the endpoint is worse than before, restore the snapshot (about 2 minutes, `docs/LIMITS.md` limit 9).

## 8. No deploys on finale day

- [ ] From the freeze (6 Dec, 18:00), only fixes, each after a snapshot. No feature merges.
- [ ] On 8 Dec and 9 Dec, no deploy at all, no `git pull` on the VM, no change to the Caddyfile, compose files or environment.
- [ ] On 9 Dec the main branch and the VM are the same commit as at the rehearsal. Write the commit id: ______
- [ ] The only allowed actions on 9 Dec are a reboot or a snapshot restore, decided by the AWS account owner after five minutes of downtime (`finale_runbook.md`, fallback A).
- [ ] `reset_demo_data` before the finale and after each judge's session.

## 9. The bag, the room, the morning

- [ ] Both laptops, chargers, an extension lead, a USB stick with the video, the deck, `rb-verify` and `docs\sample\bundle.zip`.
- [ ] Arrive early. Check the room's network and the projector before anyone else is there.
- [ ] 30 minutes before: pre-flight from `video_script.md` (`/healthz`, `get_system_health`, `reset_demo_data`).
- [ ] The runbook open on D's second screen and `qa.md` on N's.
