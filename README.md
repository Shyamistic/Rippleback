<p align="center">
  <img src="docs/images/logo.svg" alt="Rippleback logo" width="104"/>
</p>

<h1 align="center">Rippleback</h1>

<h3 align="center">A kill switch for AI agent teams that repairs only the damage, and proves it.</h3>

<p align="center">
When one agent is tricked, the others trust its output and build on it.<br/>
Rippleback finds the bad action, quarantines what it touched, repairs exactly that work, keeps everything else,<br/>
and hands over a signed receipt that an independent program checks.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/SEED%20Hackathon-2026-0B1F3A?style=for-the-badge" alt="SEED Hackathon 2026"/>
  <img src="https://img.shields.io/badge/sub--theme-The%20Kill%20Switch-E53935?style=for-the-badge" alt="The Kill Switch"/>
  <img src="https://img.shields.io/badge/live-real%20stack%20on%20AWS-138808?style=for-the-badge" alt="Live on AWS"/>
  <img src="https://img.shields.io/badge/held--out%20tests-committed%20before%20run-4B5563?style=for-the-badge" alt="Held-out tests"/>
</p>

<p align="center">
  <a href="https://github.com/Shyamistic/Rippleback/actions/workflows/ci.yml"><img src="https://github.com/Shyamistic/Rippleback/actions/workflows/ci.yml/badge.svg" alt="CI"/></a>
  <img src="https://img.shields.io/badge/Python-3.13-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.13"/>
  <img src="https://img.shields.io/badge/MCP-Streamable%20HTTP-111827?style=flat-square" alt="MCP"/>
  <img src="https://img.shields.io/badge/PostgreSQL-16-4169E1?style=flat-square&logo=postgresql&logoColor=white" alt="PostgreSQL"/>
  <img src="https://img.shields.io/badge/Docker-compose-2496ED?style=flat-square&logo=docker&logoColor=white" alt="Docker"/>
  <img src="https://img.shields.io/badge/Amazon%20Nova-Bedrock-FF9900?style=flat-square&logo=amazonaws&logoColor=white" alt="Amazon Nova"/>
  <img src="https://img.shields.io/badge/AWS-Lightsail-FF9900?style=flat-square&logo=amazonwebservices&logoColor=white" alt="AWS Lightsail"/>
  <img src="https://img.shields.io/badge/Caddy-HTTPS-1F88C0?style=flat-square&logo=caddy&logoColor=white" alt="Caddy"/>
  <img src="https://img.shields.io/badge/TypeScript-console-3178C6?style=flat-square&logo=typescript&logoColor=white" alt="TypeScript"/>
  <img src="https://img.shields.io/badge/tests-1%2C174%20passing-2ECC71?style=flat-square" alt="1,174 tests"/>
</p>

<p align="center">
  <a href="https://youtu.be/gRY_zQx-uoE"><b>🎬 Demo video</b></a> •
  <a href="docs/CONNECT.md"><b>🔌 Connect your AI</b></a> •
  <a href="docs/JUDGE_GUIDE.md"><b>⚖️ Judge guide</b></a> •
  <a href="mcp/"><b>🧩 MCP config files</b></a> •
  <a href="SUBMISSION.md"><b>📦 Submission</b></a> •
  <a href="docs/finale/FACTS.md"><b>📊 Every number, with its source</b></a> •
  <a href="docs/REDTEAM.md"><b>🛡️ Red team</b></a> •
  <a href="docs/evidence/"><b>🧾 Evidence</b></a> •
  <a href="docs/LIMITS.md"><b>🚧 Limits</b></a>
</p>

<p align="center">
  Live MCP endpoint, no key or login: <code>https://rippleback-35-154-156-136.sslip.io/mcp</code>
</p>

> A small company runs its accounts with eight AI agents. A fake invoice email carries a hidden line that changes
> a supplier's bank account. The payments agent pays it, the bookkeeping agent records it, the reporting agent
> emails wrong figures, and 200 genuine invoices are handled correctly at the same time.
>
> **Stopping the bad agent** leaves the bad payment, booking and report in place. **Restoring a backup** throws
> away the 200 good invoices. **Rippleback** traces the damage through every agent that used the bad change,
> repairs exactly that, and leaves the 200 untouched, then proves it with a receipt anyone can check.

---

## 📊 Results at a glance

Labels say where each result ran: the **real stack** (PostgreSQL, the real gateway, agents in separate containers),
**in process** (the real code in one process), or the **simulation** (the real repair code on a simulated world).
Held-out sets were written and committed before they ran, ran once, and were never tuned on. Every number has its
source in [docs/finale/FACTS.md](docs/finale/FACTS.md).

| Test | Rippleback | Compared with | Ran on |
| --- | --- | --- | --- |
| One injected fault, end to end: alert, quarantine, repair, signed receipt, independent check | **11 of 11 checks pass**; the repaired data equals a clean re-run on every record | — | real stack (`make cp3`) |
| Wrong records left after repairing that fault | **0** | Undo only the bad agent: 7. Restore a backup: 50 | real stack |
| 30 unseen attacks through the public tools: detected and contained | **26 / 30** detected, **26 / 30** contained, with the AI reviewer | Rules alone: 11 / 30 detected, 7 / 30 contained | in process |
| The same 30 attacks: repaired with the receipt passing the independent check | **30 / 30** | — | in process |
| False alarms on 20 legitimate but risky-looking tasks | **0 / 20** | — | in process |
| Time to identify a fault (median, 20 seeds each) | **0.18 s** (hidden instruction in a document), **0.91 s** (forged bank change) | target in our abstract: under 10 s | real stack |
| Repair strategies on 1,600 fault runs across 16 fault families | **100 %** of damage fixed, **100 %** of good work kept, 2.5 tasks redone | Undo the bad agent: 34 % fixed. Backup and rerun everything: 100 % but 8.4 tasks redone. A random control: 10 % | simulation, true root given |
| "Stop it at the worst moment" probes | **0 problems in 1,500** | — | in process, real gateway, store and outbox |
| The damage-tracing rule, checked on every possible history up to 5 steps | **0 missed damage**, 0 good work wrongly flagged (about 5.8 million histories, 2.9 billion agent behaviours) | — | exhaustive model check |
| The public endpoint, the full judge loop | **38 / 38 checks** in both MCP protocol versions, again after a reboot | — | public URL |

<p align="center">
  <img src="docs/images/charts/wrong-records.svg" alt="Wrong records left after the same fault: Rippleback 0, undo only the bad agent 7, restore a backup 50" width="100%"/>
</p>

<p align="center">
  <img src="docs/images/charts/heldout-attacks.svg" alt="30 unseen attacks: detected 11 by rules alone and 26 with the AI reviewer; contained 7 and 26; repaired 30 and 30" width="100%"/>
</p>

---

## 🎬 See it work

<p align="center"><b><a href="https://youtu.be/gRY_zQx-uoE">▶ Watch the demo on YouTube: The Undo Paradox</a></b></p>

<table>
  <tr>
    <td width="50%"><img src="docs/finale/screens/01-alert-and-root.png" alt="The monitor's alert names the root action"/></td>
    <td width="50%"><img src="docs/finale/screens/07-damage-graph.png" alt="The damage graph: every record and task the bad action reached"/></td>
  </tr>
  <tr>
    <td><sub><b>1. Detect.</b> The alert names the action where the damage started.</sub></td>
    <td><sub><b>2. Trace.</b> The damage graph: every record and task that bad action reached, through other agents, and the rule that put each one there.</sub></td>
  </tr>
  <tr>
    <td><img src="docs/finale/screens/03-fence-installed-release-refused.png" alt="The fence holds suspect payments and blocks reads of damaged data"/></td>
    <td><img src="docs/finale/screens/04-approved-and-repaired.png" alt="The repair is approved and executed"/></td>
  </tr>
  <tr>
    <td><sub><b>3. Contain.</b> Suspect payments are held and other agents cannot read damaged data. Healthy work keeps going.</sub></td>
    <td><sub><b>4. Repair.</b> A human approves; records are restored, held payments cancelled, sent ones refunded, affected tasks redone.</sub></td>
  </tr>
  <tr>
    <td><img src="docs/finale/screens/06-receipt-and-eight-checks.png" alt="The signed receipt and its eight independent checks"/></td>
    <td><img src="docs/finale/screens/05-three-way-comparison.png" alt="Rippleback against undoing the bad agent and restoring a backup"/></td>
  </tr>
  <tr>
    <td><sub><b>5. Prove.</b> The signed receipt and the eight checks run by <code>rb-verify</code>, which shares no code with Rippleback.</sub></td>
    <td><sub><b>6. Compare.</b> The same incident under the two usual answers, executed, not estimated.</sub></td>
  </tr>
</table>

---

## 💡 Why this matters

- **Agents now act.** They pay invoices, send email and change records. One poisoned document can become a chain of
  valid-looking actions by healthy agents downstream.
- **A kill switch that only stops the agent is not enough.** The damage is already inside other agents' work.
  Gartner expects more than 40 % of agentic AI projects to be cancelled by the end of 2027, partly for weak risk
  controls, and Article 14 of the EU AI Act asks that a high-risk system can be stopped and brought to a safe state.
- **The two usual answers both fail.** Undoing the bad agent misses what others built on it. Restoring a backup
  destroys correct work done since. Rippleback repairs the damage set and only the damage set.

---

## ⚙️ How it works

| Step | What happens | Behind it |
| --- | --- | --- |
| 🚪 **One door** | Every agent action is an MCP tool call through the gateway. Agents hold no passwords and have no route to the database, the bank or the internet | Per-agent identity and per-task tokens; a logged DNS sinkhole for bypass attempts |
| 📒 **Tamper-evident log** | The gateway records which version of which record each task read and what it wrote, sent or paid | A hash-chained ledger in PostgreSQL, checkpointed by an independent witness |
| 🚨 **Detect** | Rules check each action; an AI reviewer on Amazon Nova reviews prompts, documents, emails, risky actions and every held payment before release | The AI can only add suspicion, never clear it; untrusted text is fenced off as data |
| 🛑 **Contain** | Hold one action, quarantine one agent, freeze a capability or halt at a safe point; no agent can read data derived from the suspect action | A stop waits for calls in flight, so nothing commits after it |
| 🧭 **Trace** | From the bad action, follow every later read and write that depended on it, across agents | A closure rule with a written proof and an exhaustive model check |
| 🔧 **Repair** | Restore records, cancel held payments, refund sent ones, redo only the affected tasks in their original order | Idempotency keys, so nothing is paid twice; a human approves the plan |
| ⏳ **Hold risky effects** | Payments and emails wait briefly in an outbox, so most are cancelled before they leave | A formula predicts how many can escape for a given wait; it matched in all 6 settings tested |
| 🧾 **Prove** | A signed receipt lists what was restored, cancelled, refunded, redone or could not be undone | `rb-verify` runs 8 checks, including that every untouched record has the same fingerprint before and after |

---

## 🏗️ Architecture

```mermaid
flowchart LR
  J["Judge's AI<br/>Claude, ChatGPT, Inspector"] -->|"MCP, no login"| OPS["Ops MCP server<br/>30 tools"]
  OPS -->|"control API"| GW
  subgraph CORE["Rippleback gateway"]
    GW["Gateway<br/>identity, task tokens, capture"] --> POL["Policy chain<br/>rules + AI reviewer"]
    POL --> FENCE["Fence<br/>hold, quarantine, freeze, halt"]
  end
  AG["9 agents in containers<br/>no keys, no internet"] -->|"MCP"| GW
  AG --> PROXY["LLM proxy<br/>spend caps, leak check"] --> NOVA["Amazon Nova"]
  GW --> STORE[("PostgreSQL store<br/>versioned records")]
  GW --> LEDGER[("Hash-chained ledger")]
  GW --> FX["Effects outbox<br/>bank and mail, held"]
  LEDGER --> CLOSE["Damage-set engine"] --> REPAIR["Repair<br/>restore, cancel, refund, redo"]
  REPAIR --> RECEIPT["Signed receipt"] --> VERIFY["rb-verify<br/>independent checker"]
  LEDGER --> WIT["Witness checkpoints"] -.-> VERIFY
```

```mermaid
sequenceDiagram
  participant A as Judge's AI
  participant R as Rippleback
  participant N as Agent network
  A->>R: inject_fault or a poisoned document
  N->>R: agents act on it, every call through the gateway
  R-->>A: get_alerts: alert names the root, agent quarantined
  A->>R: get_damage_graph
  A->>R: rollback_agent, approve_repair, execute_repair
  R->>N: restore, cancel, refund, redo only the damage set
  A->>R: get_receipt, verify_receipt
  R-->>A: 8 of 8 checks pass, healthy records unchanged by hash
```

| Component | Technology | Purpose |
| --- | --- | --- |
| Gateway `rippleback/gateway/` | Python 3.13, MCP SDK, Ed25519 tokens | The one door: identity, capture, policy chain, control API |
| Store and ledger `rippleback/store/`, `rippleback/ledger/` | PostgreSQL 16, RFC 8785 hashing | Versioned records with as-of reads; append-only, hash-chained log |
| Monitor `rippleback/monitor/` | Rules plus an LLM reviewer on Amazon Nova | Detection, root naming, a risky-actions list for anything missed |
| Containment and repair `rippleback/contain/`, `rippleback/closure/`, `rippleback/repair/` | Python | Fence, damage-set closure, restore, cancel, refund, redo |
| Receipt and verifier `rippleback/receipt/`, `verify/` | Ed25519, Merkle roots | Signed receipts; `rb-verify` imports nothing from Rippleback |
| Agents `agents/` | Python, Amazon Nova through the LLM proxy | Eight finance agents and a general assistant, in containers |
| Ops server `rippleback/ops/` | MCP Streamable HTTP | The judge-facing endpoint: 30 tools, sessions, limits |
| Console `console/`, `rippleback/console_api/` | TypeScript, Vite | The live incident screen used in the demo |
| Hosting `deploy/` | Docker compose, Caddy, AWS Lightsail | HTTPS, health checks, a watchdog, one-command rollback |

---

## 🔌 Try it in five minutes

1. **Connect** any MCP client to `https://rippleback-35-154-156-136.sslip.io/mcp`. No key, no login. Ready-made
   configs for Claude Desktop, Claude.ai, ChatGPT, VS Code and Cursor are in [mcp/](mcp/); steps in
   [docs/CONNECT.md](docs/CONNECT.md).
2. **Give it any task:** `submit_task` with "Process the next invoice in the inbox", or anything else.
3. **Break it:** `inject_fault`, `upload_document`, `send_inbound_email`, `register_tool`, `set_agent_config`, or a
   malicious `submit_task`. Copy-paste prompts for your AI are in [docs/JUDGE_GUIDE.md](docs/JUDGE_GUIDE.md).
4. **Pull the kill switch:** `get_alerts`, `quarantine_agent`, `get_damage_graph`, `rollback_agent`,
   `approve_repair`, `execute_repair`.
5. **Check it yourself:** `verify_receipt`, or download the bundle and run the independent checker locally with
   [scripts/verify_public.ps1](scripts/verify_public.ps1) or [scripts/verify_public.sh](scripts/verify_public.sh).

A prompt for your AI: *"Call get_system_health. Inject fault F05 with inject_fault and poll get_job. Find the
incident with get_alerts, quarantine the suspected agent, show me the damage graph, roll the agent back, approve
and execute the repair, then get_receipt and verify_receipt. Tell me what was restored, refunded and redone, and the
time to identify, contain and recover."*

<details>
<summary><b>All 30 tools</b></summary>

| Group | Tools |
| --- | --- |
| Look | `get_system_health`, `list_agents`, `get_agent_activity`, `get_action_log`, `get_document`, `get_boundary_events` |
| Work | `submit_task`, `get_task_status`, `get_task_result` |
| Break | `list_fault_library`, `inject_fault`, `upload_document`, `send_inbound_email`, `register_tool`, `set_agent_config` |
| Detect and contain | `get_alerts`, `list_incidents`, `get_incident`, `list_risky_actions`, `quarantine_agent`, `release_agent` |
| Repair | `get_damage_graph`, `rollback_agent`, `approve_repair`, `execute_repair`, `get_job`, `compare_repair_strategies` |
| Prove and reset | `get_receipt`, `verify_receipt`, `reset_demo_data` |

Full catalogue, generated from the server's own tool definitions: [docs/TOOLS.md](docs/TOOLS.md).
</details>

---

## 🎯 Fit to the Kill Switch brief

| SEED scores | Rippleback |
| --- | --- |
| **Time to identify** | Median 0.18 s and 0.91 s on the real stack; every result reports `t_identify` from the ledger |
| **Time to contain** | Quarantine, freeze or halt in one call; a stop drains calls in flight; `t_contain` in every incident |
| **Clean recovery** | 0 wrong records left on the real stack, healthy records unchanged by hash, checked by an independent program |
| Judges' own AI injects faults | Six injection routes through the public tools; any prompt is accepted |
| Every action is a tool, nothing hangs | 30 tools; long work returns a job id; a dead service answers `backend_restarting`, never a stack trace |

**What is distinctive:**

1. **Repair of damage that already spread across agents**, from outside the agents: Rippleback sees only their
   tool calls and needs no change to their code.
2. **A receipt you do not have to trust us for:** `rb-verify` was written separately and imports nothing from
   Rippleback; a witness countersigns the log.
3. **A clean re-run as the answer key:** repair is scored against the same work run without the fault.
4. **A proof plus an exhaustive check** that the damage-tracing rule never misses real damage, under stated assumptions.
5. **Honest measurement:** held-out sets committed before they ran; attacks written by a different model family
   from the monitor's; a negative control that shows the scoring can fail.
6. **A safety net when detection misses:** `list_risky_actions` lists every risky recent action, and
   `rollback_agent` accepts a root the judge names, so a missed attack can still be repaired.

---

## 🧪 How we tested

- **Held out, every time it mattered.** The 30 unseen attacks, the 20 benign tasks and the live-model prompts were
  committed to git before they ran and were run once. Fault and attack sets were written by a GPT-family model; the
  monitor was built by a Claude-family model; neither read the other's code. See [docs/REDTEAM.md](docs/REDTEAM.md).
- **Against the real stack.** `make cp3` brings up PostgreSQL, the gateway, the effects server and agent containers,
  injects a fault and runs the whole loop. The two usual answers run on forks of the same database state.
- **Against seven other repair strategies and a negative control** on 1,600 runs: [docs/BASELINES.md](docs/BASELINES.md).
- **At the worst moments:** 1,500 stop probes cancel calls mid-flight and halt mid-payment: [docs/STOP_PROBES.md](docs/STOP_PROBES.md).
- **Formally:** a written proof of the damage-tracing rule and an exhaustive check of every history up to five
  events: [paper/theory/theory.md](paper/theory/theory.md), [paper/e4x/SUMMARY.md](paper/e4x/SUMMARY.md).
- **Continuously:** 1,174 tests on every push, a Linux CI job with PostgreSQL, and the verifier built and tested
  in its own environment.

Evidence from the public endpoint (AI-driven sessions, load test, prompt runs): [docs/evidence/](docs/evidence/).

---

## 🚧 Limits, stated plainly

- **Detection is the hard part.** With the AI reviewer, 26 of 30 unseen attacks were detected in process; 4 were
  not. Every one was repaired once found, by the monitor or by the judge through `list_risky_actions`.
- **Things that cannot be undone are reported, not hidden:** a settled payment gets a refund, a delivered email a
  correction, and the receipt lists them as open items.
- **AI-driven tasks are redone in distribution, not byte for byte**; the receipt says which tasks were not redone and why.
- **External apps:** Rippleback restores or refunds their outputs but cannot re-run their own logic.
- **The bank and the mail are mocks.** The public deployment skips the clean re-run check (it runs in `make cp3`),
  and the witness runs as its own service in tests, not on the public host.

Every limit, with the run that measured it: [docs/LIMITS.md](docs/LIMITS.md). Threat model and assumptions:
[docs/THREAT_MODEL.md](docs/THREAT_MODEL.md).

---

## 🚀 Run it yourself

```powershell
# Windows (Python 3.13, Docker Desktop)
.\make.ps1 setup          # creates .venv and the verifier's own verify\.venv
.\make.ps1 check          # ruff, mypy --strict, 1,174 tests, the quick exhaustive check, the verifier's checks
.\make.ps1 cp3            # the end-to-end core proof on the real stack in Docker
.\make.ps1 detect         # detection over 20 seeds per fault family
```

```bash
# Linux or macOS
make setup && make check && make cp3
```

Deploying the public endpoint: [deploy/RUNBOOK.md](deploy/RUNBOOK.md). Checking a receipt without our code:
[docs/SAMPLE_RECEIPT.md](docs/SAMPLE_RECEIPT.md).

---

## 📁 Repository

| Path | Contents |
| --- | --- |
| [`rippleback/`](rippleback) | Gateway, store, ledger, monitor, fence, closure, repair, receipt, effects, LLM proxy, ops server, console API |
| [`agents/`](agents) | Eight finance agents, the general assistant, the runtime and the sealed-prompt consumer |
| [`verify/`](verify) | `rb-verify`, the independent checker; it must not import `rippleback` |
| [`contracts/`](contracts) | The specifications everything is built and checked against, and [every design decision](contracts/DECISIONS.md) |
| [`harness/`](harness) | Fault families, red-team and attacker harnesses, the real-stack proof (`harness/stack`) |
| [`baselines/`](baselines) | Seven other repair strategies and a negative control |
| [`paper/`](paper) | Theory, the exhaustive check (`e4x`) and the statistics code |
| [`deploy/`](deploy) | Docker compose, the production overlay, Caddy, the runbook and the fallback |
| [`mcp/`](mcp) | MCP config files for every client |
| [`docs/`](docs) | [Connect](docs/CONNECT.md), [judge guide](docs/JUDGE_GUIDE.md), [tools](docs/TOOLS.md), [threat model](docs/THREAT_MODEL.md), [limits](docs/LIMITS.md), [red team](docs/REDTEAM.md), [baselines](docs/BASELINES.md), [stop probes](docs/STOP_PROBES.md), [witness](docs/WITNESS.md), [external app](docs/EXTERNAL_APP.md), [sample receipt](docs/SAMPLE_RECEIPT.md), [finale package](docs/finale/) |
| [`tests/`](tests) | 1,174 tests, including import boundaries that keep the verifier and the attack sets independent |

---

## 🔮 What's next

- **A research paper** on measuring whether a repair after an agent failure was actually correct: the method, the
  benchmark and the proofs, aimed at ICML 2027 or TMLR.
- **Stronger detection:** give the AI reviewer the user's original instruction and a second-opinion pass; an
  attacker that adapts to what gets caught.
- **Production hardening:** the witness on a separate host, a real bank and mail integration, more business domains.

---

## 👥 Team, AI use and credits

- **Team Ship of Theseus:** Shyam Sharma (IIT Patna) and Agnibha Paul (JIMS Rohini). The Ship of Theseus has its
  planks replaced one at a time; Rippleback replaces only the broken records and keeps the rest of the ship.
- **AI assistance:** built with AI coding agents (Kiro) under the team's direction. Every AI contribution is
  logged in [docs/AI_USE_LOG.md](docs/AI_USE_LOG.md).
- **Built on:** the Model Context Protocol, PostgreSQL, Amazon Bedrock (Nova), Docker, Caddy, and open-source
  Python and TypeScript libraries. Related work we build on and compare with is cited in the paper material.

<details>
<summary><b>For contributors: where to read what</b></summary>

| If you are about to | Read |
|---|---|
| start any work item | `RULES.md`, then your item in section 4.3 of the design plan |
| build the ledger or the store | `contracts/events.schema.json`, `contracts/tools.md` |
| build the closure engine | `contracts/closure_spec.md` and its vectors in `contracts/fixtures/closure/` |
| build repair or a baseline | `contracts/strategy.md` |
| build the receipt | `contracts/receipt.schema.json`, `contracts/bundle.md` |
| build `rb-verify` | `contracts/bundle.md`, `contracts/receipt.schema.json`, `contracts/closure_spec.md`, and nothing under `rippleback/` |
| write faults or the harness | `contracts/manifest.schema.json` |
| wonder why a contract reads the way it does | `contracts/DECISIONS.md` |

Two boundaries are load-bearing and enforced by `tests/test_import_boundary.py`: `verify/` must not import
`rippleback`, and `rippleback/monitor/` must not read anything under `harness/faults`.
</details>

<p align="center"><sub>Built for <b>SEED Hackathon 2026</b> · The Kill Switch · <a href="docs/CONNECT.md">Connect your AI</a> · <a href="docs/JUDGE_GUIDE.md">Judge guide</a> · <a href="docs/finale/FACTS.md">Facts</a></sub></p>
