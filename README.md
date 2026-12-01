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

Built and tested (901 tests pass, 30 skipped because they need PostgreSQL or are opt-in): the gateway with task tokens, capture and the control API; the
store (memory and PostgreSQL) and the hash-chained ledger; the closure engine (damage sets),
containment and the fence; the monitor, the repair engine, the signed receipt and the independent
verifier `rb-verify`; the fault harness and two baselines; the LLM proxy (spend cap, response
cache, cross-task leak check) and per-class hold windows; the stateless ops MCP server on `/mcp`.

What runs where, stated plainly:

- **The public MCP endpoint is a simulation.** It serves 20 tools. The 13 demo tools run four
  scripted agents through an in-process stand-in for the gateway, and its alerts come from a
  stand-in document scanner, not the monitor. The repair tools (`rollback_agent`, `approve_repair`,
  `execute_repair`, `get_receipt`, `verify_receipt`, `list_incidents`, `get_incident`) run the real
  closure, fence, repair and receipt code on a separate simulated World (`rippleback/repair/sim.py`:
  the real `GatewayCore`, an in-memory store, the outbox and a mock bank), and `verify_receipt` runs
  the real `rb-verify` on its bundle. `get_system_health.backend` says `simulation`.
- **Not done yet:** the gateway is not wired to PostgreSQL in compose, the monitor is not in the
  gateway's policy chain, repair is not attached to the real stack (agents in containers have no
  redo path), the eight-agent network and its sealed-prompt consumer run only in tests with a fake
  model, there are no red-team tools on the endpoint, and the 16 fault families exist only as
  simulation injectors. Nothing here has been
  measured on the real stack. Those are the next runs.

For SEED's 2 Dec checkpoint start at [CHECKPOINT.md](CHECKPOINT.md). To connect an assistant and run
the Kill Switch loop: [docs/CONNECT.md](docs/CONNECT.md). The rest:
[tool catalogue](docs/TOOLS.md), [threat model](docs/THREAT_MODEL.md),
[limits](docs/LIMITS.md), [sample receipt](docs/SAMPLE_RECEIPT.md).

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
