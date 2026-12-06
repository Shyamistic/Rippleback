# Rippleback

An MCP gateway that repairs errors after they have spread across an agent network.

Stopping a faulty agent and undoing its changes does not work once healthy agents have used its
output. Rippleback sits in front of an agent network it did not build and records, for every task,
which record versions, documents and messages it read and what it wrote, sent or paid. Given a root
— from a detector, an operator or a later audit — it computes the smallest set of work that root
could have influenced, stops that set spreading, restores or compensates it, redoes only the tainted
tasks, and issues a receipt anyone can recompute.

Detection is heuristic. Repair, given a root, is a theorem.

Team Ship of Theseus (Shyam Sharma, Agnibha Paul) for SEED Hackathon 2026, sub-theme The Kill
Switch, with the research paper aimed at ICML 2027.

## State
State of main on 7 Dec 2026. `.\make.ps1 check` passes (ruff, ruff format, `mypy --strict`, pytest, the quick
exhaustive check, the verifier tests). The submission package is [SUBMISSION.md](SUBMISSION.md); judges start at
[docs/JUDGE_GUIDE.md](docs/JUDGE_GUIDE.md) and the MCP config files are in [mcp/](mcp/).
On the real stack in Docker (the bank and the mail are mocks), merged and tagged `cp3-core-proof`:
- The gateway with a PostgreSQL store and hash-chained ledger, an effects server with an outbox and hold
  windows, the monitor in the policy chain, the LLM proxy on Amazon Nova, and eight agents in containers.
- `make cp3`: all 11 verdicts pass. The monitor's alert names the root of one F05 fault, the fence survives a
  gateway restart, the repair finishes, `rb-verify` passes, and the repaired state equals the fault-free twin.
  On forks of the same incident, agent-only undo leaves 7 wrong records, a snapshot restore 50, Rippleback 0.
- 200 invoices as 800 tasks with 0 failed and a ledger of 19,600 events; eight agents, 1,410 tasks, 0 failed.
  The agents in these runs are scripted.
- `make detect` (F01, F05, F06, 20 seeds each, through the real gateway): all detected; the alert named the root for F01 and F05 (median 0.18 s and 0.91 s), not for F06.
- A held-out check on live Nova: 14 of 15 prompts right on end state (one process, not Docker).
On the public endpoint (the real stack on one 4 GB VM):
- **The public MCP endpoint runs the real stack since 7 Dec 2026** (`get_system_health.backend` says `gateway`): all 29 tools, the real gateway, ledger, monitor, effects server and ten agents in containers (list_agents on the public URL, 7 Dec: approver, assistant, inbox, matcher, orchestrator, payments, reconciler, reconciler-reporter, reporter, vendor-master) in mode l1 on Amazon Nova, with a mock bank and mock mail, on one 4 GB Lightsail VM. The demo driver (`deploy/demo_driver.py`) passed 38 of 38 steps on the public URL in both protocol eras, and again after a reboot: a sealed task, F05 injected through sealed prompts, the monitor's alert, quarantine, rollback, approval, repair, a signed receipt and `rb-verify` (seven checks pass, the twin check is skipped on the real stack, `docs/LIMITS.md` row 45). Tasks a repair cannot re-run (the orchestrator's and the assistant's) are listed as not redone with a reason (D00-73, row 46). Source: `reports/R5b.md`.
- The loop on the real stack: get_system_health, eset_demo_data, submit_task, inject_fault, get_alerts, quarantine_agent, get_damage_graph, ollback_agent, pprove_repair, execute_repair, get_receipt, erify_receipt, get_incident, elease_agent. Judges may reset freely: eset_demo_data is refused only while another session has an open incident or a task in flight ([docs/CONNECT.md](docs/CONNECT.md) section 6).
- Red-team Phase 1 (R13, a development set, not a held-out result; run in process on the simulation World with the real gateway, monitor and repair code, not Docker): 44 attacks in 11 categories through the public tools. The monitor detected and contained 12 of 44. For 39 of 44 the repair finished and `rb-verify` passed, after the judge quarantined the agent in the cases the monitor missed. Source: `reports/R13-phase1-results.md`.
On the simulation (real closure, fence, repair and receipt code on a simulated world):
- Baselines B1 to B7 and a negative control (1,600 runs, true root given): Rippleback recall 1.000, retention
  1.000, 2.5 tasks redone; the negative control's recall is 0.101. The attacker, an unmodified Strands app and
  console v1 also ran on the simulation.
Other checks: 500 stop probes in one process, run three times: 0 violations in four classes after the `timeout_zombie` fix (23 before), the
head-hash witness, and an exhaustive check of the damage-set rule on every log of three and four events (0
violations, revision 2.2).
**Not done:** containment time on the real stack and root naming for F06 duplicate payments; held-out fault families (R13 Phase 2 and the 30 held-out prompts are run after the final redeploy); the typeset proof. [docs/LIMITS.md](docs/LIMITS.md)
lists each with its run.
For SEED's 2 Dec checkpoint start at [CHECKPOINT.md](CHECKPOINT.md). To connect an assistant and run the Kill
Switch loop: [docs/CONNECT.md](docs/CONNECT.md). The rest: [tool catalogue](docs/TOOLS.md),
[threat model](docs/THREAT_MODEL.md), [limits](docs/LIMITS.md), [sample receipt](docs/SAMPLE_RECEIPT.md).
## Getting started

```bash
python3.13 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e ".[dev]"
make check
```

On Windows, where there is no GNU make:

```powershell
& "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe" -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\make.ps1 check
```

The deployment skeleton and the gateway-bypass check:

```bash
export RB_PG_PASSWORD="$(openssl rand -hex 16)"   # local only; compose has no default
docker compose -f deploy/compose.yaml up -d
docker compose -f deploy/compose.yaml exec agent getent hosts postgres   # must fail
```

`deploy/README.md` has the full boundary check.

## Where to read what

| If you are about to | Read |
|---|---|
| start any work item | `RULES.md`, then your item in section 4.3 of the design plan |
| build the ledger or the store | `contracts/events.schema.json`, `contracts/tools.md` |
| build the closure engine | `contracts/closure_spec.md` and its ten test vectors in `contracts/fixtures/closure/` |
| build repair or a baseline | `contracts/strategy.md` |
| build the receipt | `contracts/receipt.schema.json`, `contracts/bundle.md` |
| build `rb-verify` | `contracts/bundle.md`, `contracts/receipt.schema.json`, `contracts/closure_spec.md`, and nothing under `rippleback/` |
| write faults or the harness | `contracts/manifest.schema.json` |
| wonder why a contract reads the way it does | `contracts/DECISIONS.md` |

## Layout

See `RULES.md` section 1. Two boundaries in it are load-bearing and enforced by
`tests/test_import_boundary.py`: `verify/` must not import `rippleback`, and `rippleback/monitor/`
must not read anything under `harness/faults`.

## What we do not claim

We do not claim to detect every fault, to unsend an email or to recall money that has settled, to
reproduce an LLM's work byte for byte, or to protect channels the gateway does not mediate. The
receipt lists open items and unmediated channels instead of implying otherwise.
