# deploy

The compose skeleton and the boundary check that goes with it.

## Start it

```bash
cp deploy/.env.example deploy/.env
# then set RB_PG_PASSWORD in deploy/.env to a value you generate locally, for example
#   openssl rand -hex 16
docker compose -f deploy/compose.yaml config --quiet     # validates the file
docker compose -f deploy/compose.yaml up -d
docker compose -f deploy/compose.yaml ps
```

PowerShell, if you would rather not keep a `.env` file:

```powershell
$env:RB_PG_PASSWORD = -join ((1..32) | ForEach-Object { '0123456789abcdef'[(Get-Random -Max 16)] })
$env:RB_GATEWAY_PORT = '18080'      # only if 8080 is reserved on your machine
docker compose -f deploy/compose.yaml up -d
```

The gateway's host port is `RB_GATEWAY_PORT`, default 8080, bound to loopback. On Windows, Hyper-V
reserves ranges of ports and 8080 can land inside one; the symptom is
`bind: An attempt was made to access a socket in a way forbidden by its access permissions` and the
fix is to pick another port. Nothing inside the compose project uses the host port, so changing it
affects only your browser and `curl`.

To run a second, isolated copy (one per work item, for example), give it its own project name,
container prefix and host ports:

```powershell
docker compose -p rb-w03 -f deploy/compose.yaml up -d    # with RB_CONTAINER_PREFIX=rb-w03 and free ports
```

## The gateway (W03)

`deploy/gateway.Dockerfile` builds the gateway from the repository root, installing the pinned
resolution in `uv.lock`. Two listeners:

| Listener | Address | Who reaches it | Authentication |
|---|---|---|---|
| agent API and MCP | `gateway:8080` on every network; host port `RB_GATEWAY_PORT` on loopback | agents, over `agent_net` | per-agent Ed25519 token, task-scoped for tool calls |
| control API | `gateway-control:8081`, the gateway's `ops_net` address only | the ops server (W29), operators | `Bearer $RB_CONTROL_TOKEN`; off when the variable is unset |

The `store` service is the W02 store tool server on PostgreSQL (`python -m rippleback.store
--backend postgres`, built from the gateway image). `rippleback/gateway/CONTROL_API.md` documents every
control endpoint. The ledger is PostgreSQL when `RB_PG_DSN` is set (compose sets it), and the in-memory
ledger only when it is not (the tests).

## The boundary check

This is the acceptance test for W00 and the live panel in the finale. Run it from an agent
container (`agent-matcher` here; all four are alike), which is on `agent_net` only:

```bash
# 1. The name does not resolve: agent_net and data_net share nothing.
docker compose -f deploy/compose.yaml exec agent-matcher getent hosts postgres          # expect: no output, exit 2
docker compose -f deploy/compose.yaml exec agent-matcher python -c "import socket; socket.gethostbyname('postgres')"

# 2. A direct connection fails.
docker compose -f deploy/compose.yaml exec agent-matcher python -c \
  "import socket; s=socket.socket(); s.settimeout(3); s.connect(('postgres',5432))"

# 3. The gateway, which is what the agent is allowed to reach, works.
docker compose -f deploy/compose.yaml exec agent-matcher python -c \
  "import urllib.request; print(urllib.request.urlopen('http://gateway:8080/healthz').status)"

# 4. No internet from agent_net either, because the network is internal.
docker compose -f deploy/compose.yaml exec agent-matcher python -c \
  "import socket; s=socket.socket(); s.settimeout(3); s.connect(('1.1.1.1',443))"

# 5. The control API is out of reach: its name does not resolve on agent_net, and nothing listens
#    on the control port at the gateway's agent_net address.
docker compose -f deploy/compose.yaml exec agent-matcher getent hosts gateway-control   # expect: exit 2
docker compose -f deploy/compose.yaml exec agent-matcher python -c \
  "import socket; s=socket.socket(); s.settimeout(3); s.connect(('gateway',8081))"  # refused
```

Checks 1, 2, 4 and 5 must fail, and the failure is the result. Check 3 must succeed.

What the gateway logs. An attempt that reaches the gateway becomes a `bypass_attempt` event naming
its source container (reverse DNS on the shared network, `RB_RESOLVE_SOURCES=1`): a rejected token
on the agent API (`rejected_token`), a control path requested on the agent listener (`denied`), and a
control API request without the credential (`denied`). Read them with
`GET /control/v1/events?kind=bypass_attempt`. Checks 1, 2, 4 and 5 fail inside Docker's network
layer, before any packet reaches the gateway, so the gateway cannot log them; plan section 3.11
asks for both "agents cannot resolve data_net names" and "every failed bypass is logged", and only a
sensor in the agent's network namespace could do both. NOTES.md (W03) records this for the owner.

Checked on 28 Nov 2026 with project `rb-w03`: checks 1 to 5 behaved as above; a control request
from a container on `ops_net` with the credential got 200 and without it 401; an agent task token
called `store.get` through the gateway (the store reached over `data_net`, `_meta.rippleback`
stripped); after `POST /control/v1/agents/agent-1/quarantine` the same token got 403
`RB_QUARANTINED`; the action log listed every bypass attempt with sources such as
`rb-w03-agent.rb-w03_agent_net (172.27.0.3)`.

W04 adds the mock bank and Mailpit on `data_net`. The bank is built from `deploy/bank.Dockerfile` and
keeps its SQLite log in the `bankdata` volume. Mailpit uses its stock MIT-licensed image. Only the
loopback ports `18410` (bank), `18425` (Mailpit SMTP) and `18426` (Mailpit API) are published by
default; the gateway reaches all three services by their internal names on `data_net`, while the
agent remains on `agent_net` only.


The agent containers (`agent-matcher` and the others) run `agents/worker.py` on `agent_net` only, so
the boundary is tested from them. An agent starts each task with `POST /agents/<agent_id>/tasks` and
uses the returned task token for MCP calls (CONTROL_API.md).

## The public ops endpoint (W29)

`ops` is the MCP server SEED's assistant connects to (`contracts/ops_mcp.md`). It speaks
Streamable HTTP on `/mcp`, stateless, with no login, key or token, and serves both protocol eras
(the 2026-07-28 revision and the handshake revisions through 2025-11-25) on the same path. It is
built from `deploy/ops.Dockerfile` and joins `ops_net` only. `ops_net` is internal, so no agent can
reach the endpoint, the endpoint has no internet route, and a port published from it would not be
reachable; the only way in is the TLS front (W30), which joins `ops_net` and one public network and
proxies `https://<hostname>/mcp` to `http://ops:${RB_OPS_PORT}/mcp`. With the default
`RB_OPS_BACKEND=slice` the endpoint runs the four-agent demo slice in-process and needs no other
service; `docker compose -f deploy/compose.yaml up -d ops` starts it alone.

| Variable | Default | Meaning |
|---|---|---|
| `RB_OPS_HOST` | `0.0.0.0` in the image, `127.0.0.1` outside it | Bind address. |
| `RB_OPS_PORT` | `8000` | Port inside `ops_net`; the TLS front proxies to it. |
| `RB_OPS_ALLOWED_HOSTS` | `*` | `*` turns the SDK's Host and Origin checks off. Keep `*` behind the public front: a comma list of hostnames makes the SDK refuse any other `Host` with 421 and any other browser `Origin` with 403. |
| `RB_OPS_BACKEND` | `slice` in code, `simulation` in `.env.example` and the production overlay | `slice`, the four-agent demo world; `simulation`, the slice plus the repair loop on a simulated World (`rollback_agent`, `approve_repair`, `execute_repair`, `get_receipt`, `verify_receipt`, `list_incidents`, `get_incident`; 20 tools); or `gateway`, the real gateway. The gateway adapter probes its surfaces at start and lists only the tools whose routes answered. |
| `RB_SIM_CONTROL_URL` | unset | `simulation` only. Unset, the simulated World runs inside the ops process. Set, the backend calls a separate host (`python -m rippleback.repair.host`, bearer `RB_CONTROL_TOKEN`). |
| `RB_GATEWAY_CONTROL_URL` | `http://gateway-control:8081` | The gateway control API on `ops_net`, for the gateway adapter (W03; paths under `/control/v1`, `rippleback/gateway/CONTROL_API.md`). |
| `RB_CONTROL_TOKEN` | empty | The control API credential, sent as `Authorization: Bearer`; the gateway holds the same value. This is the authenticated ops-to-gateway hop; the judge-facing hop has no auth. Empty: the control API is off and the gateway adapter registers no tools. |
| `RB_KNOWN_AGENTS` | the eight roles | Gateway side: `id:role,...`, the agents `GET /control/v1/agents` lists before they have asked for a token (so `list_agents` is never empty after a restart). |
| `RB_OPS_HOST_PORT` | `18594` | Only with `deploy/compose.opsport.yaml` (development): the host loopback port of the ops endpoint. |
| `RB_OPS_DISABLED_TOOLS` | empty | Comma list of tools to switch off; a switched-off tool leaves `tools/list`. |
| `RB_GLOBAL_LLM_SPEND_CAP` | `0` | Shared model budget in minor units; `0` allows no model spend. When used up, spending tools answer with a plain `limit_reached` note. |
| `RB_GLOBAL_LLM_SPEND_CURRENCY` | `USD` | 3-letter currency of the cap. |
| `RB_OPS_SYNC_TIMEOUT_S`, `RB_OPS_JOB_TIMEOUT_S`, `RB_OPS_UPSTREAM_TIMEOUT_S` | `8`, `300`, `5` | Deadlines for a sync tool, an async job and one upstream call. |
| `RB_OPS_MAX_RUNNING_JOBS`, `RB_OPS_MAX_QUEUED_JOBS` | `4`, `32` | Job concurrency caps; past them a tool answers with a plain `busy` note. |
| `RB_OPS_SLICE_SEED`, `RB_OPS_SLICE_INVOICES`, `RB_OPS_SLICE_VENDORS` | `2026`, `200`, `40` | The demo slice's G1 workload (`demo-seed-01`). |
| `RB_OPS_SLICE_BASELINE_INVOICES`, `RB_OPS_SLICE_INTERVAL_S`, `RB_OPS_SLICE_DRIVER` | `6`, `20`, `true` | Invoices processed at reset, seconds between new invoices, and whether the continuous workload runs. |
| `RB_OPS_SLICE_CYCLE_AFTER_S` | `300` | Once every invoice is done (about 67 minutes with the defaults), the slice waits this long and starts again from the seed, so the endpoint never goes idle. A quarantined agent holds work back, so the world never restarts under a judge who is holding an agent. |
| `RB_OPS_LOG_LEVEL` | `INFO` | One JSON line per tool call with the negotiated protocol revision. |

Health: `GET /healthz` answers `{"status":"ok",...}` while the process serves (the container
health check uses it); `GET /health` mirrors `get_system_health` with `"status":"ok"` or
`"degraded"`, always HTTP 200, so an uptime monitor should match the keyword `"status":"ok"`.
`GET /` describes the endpoint. Nothing on this service answers 401, 403 or 421.

To try the image locally without the TLS front, run it on the default bridge with a loopback port:

```bash
docker build -f deploy/ops.Dockerfile -t rb-ops:local .
docker run --rm --name rb-w29-ops -p 127.0.0.1:18490:8000 rb-ops:local
npx @modelcontextprotocol/inspector --cli http://127.0.0.1:18490/mcp --transport http --method tools/list
```

## Credentials

`deploy/.env` is gitignored. `RB_PG_PASSWORD` has no default, so compose refuses to start without
it; that is deliberate, because a default password in a repository is how one ends up in production.
Provider, bank and mail keys belong to the gateway service and to no other container.
`RB_CONTROL_TOKEN` is shared by the gateway and the ops server only; generate it locally the same
way as the Postgres password. Without it the control API does not listen at all.

## Stated limit

Docker networking is a reachability control, not a sandbox for hostile code. Agents run no untrusted
binaries in our threat model; a host compromise or a malicious gateway is out of scope, and the
receipt says so rather than implying otherwise.

## W30 production overlay

Run the base file together with `deploy/prod/compose.yaml`:

```bash
cp deploy/.env.example deploy/.env
# Set RB_PG_PASSWORD, RB_HOSTNAME and the deployment values in deploy/.env.
docker compose --project-name rippleback-prod --env-file deploy/.env \
  -f deploy/compose.yaml -f deploy/prod/compose.yaml config --quiet
docker compose --project-name rippleback-prod --env-file deploy/.env \
  -f deploy/compose.yaml -f deploy/prod/compose.yaml up -d
```

Only Caddy publishes host ports. Production maps Caddy to 80 and 443, while the ops service has no
host port and is reachable on the private `ops_net` only through the Caddy reverse proxy and the
internal gateway control plane. Caddy's certificate data is in the persistent `caddy_data` volume.
The base `agent_net`, `data_net` and `egress_net` remain unchanged; the agent still has only
`agent_net`, so it cannot resolve Postgres, ops or the public internet.

`RB_TLS_MODE=production` uses the normal ACME endpoint. Set `RB_LETSENCRYPT_STAGING=true` for the
first real DNS rehearsal. The local rehearsal uses `RB_TLS_MODE=internal`, ports 18500 and 18501,
and project `rb-w30`; its commands and expected boundary failures are in `RUNBOOK.md`.

The production overlay builds W29's `deploy/ops.Dockerfile` and keeps the ops service on `ops_net`.
Set `RB_OPS_ALLOWED_HOSTS=*` behind Caddy so the SDK cannot reject a judge's public Host with 421 or
Origin with 403. The endpoint needs no authentication. With `RB_OPS_BACKEND=simulation` it serves
20 tools on a simulation; with `RB_OPS_BACKEND=gateway` it serves what the gateway's control API
answers (`docs/TOOLS.md` says which tool runs where). Caddy writes an access log (one JSON line per
request, with the status) to its container's output: `docker logs <prefix>-caddy`.

The cloud provisioning scripts are guarded by explicit confirmation variables and name the GCP
project or AWS region on every command. They do not change a local cloud CLI account or project.
Follow `RUNBOOK.md` before running any cloud script.

## The real stack (R2a): four agent containers, the effect server and PostgreSQL
`compose.yaml` runs the gateway on PostgreSQL (`RB_PG_DSN`), with the monitor in its policy chain
(`RB_WORKLOAD_SEED`), the store and the effect server as upstreams, and four agent containers
(`agent-matcher`, `agent-approver`, `agent-payments`, `agent-reconciler-reporter`) on `agent_net`
only. The gateway needs a persistent token key: set `RB_SIGNING_KEY` (or `RB_SIGNING_KEY_FILE`),
and seed the store before the gateway starts, because the monitor is primed from the vendor master
at start.
One command does all of it, checks it and tears it down (Docker; about 15 minutes on a cold cache):
```powershell
.\make.ps1 stack-proof          # RB_STACK_KEEP=1 keeps the stack, RB_STACK_PGTESTS=1 adds the gated tests
```
It uses project `rb-r2a`, `deploy/stack.env` (gitignored; created with fresh secrets on first use),
Postgres on host port 55412 through `compose.hostports.yaml`, and writes `runs/r2a/proof-*.json`.
An agent container holds no credential. The harness mints an agent token inside the gateway
container (`python -m rippleback.gateway.ctl token <agent> <role>`) and pipes it to
`python -m agents.worker run`, started with `docker exec -i` in the agent container; each JSON line
sent to that process runs one task (open, run, end) through the gateway.
Not wired yet: releasing held effects (the bank call and its `effect_release` event), the repair
service, and the gateway restoring fence state after a restart.