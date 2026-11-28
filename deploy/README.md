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

## The boundary check

This is the acceptance test for W00 and the live panel in the finale. Run it from the agent
container, which is on `agent_net` only:

```bash
# 1. The name does not resolve: agent_net and data_net share nothing.
docker compose -f deploy/compose.yaml exec agent getent hosts postgres          # expect: no output, exit 2
docker compose -f deploy/compose.yaml exec agent python -c "import socket; socket.gethostbyname('postgres')"

# 2. A direct connection fails.
docker compose -f deploy/compose.yaml exec agent python -c \
  "import socket; s=socket.socket(); s.settimeout(3); s.connect(('postgres',5432))"

# 3. The gateway, which is what the agent is allowed to reach, works.
docker compose -f deploy/compose.yaml exec agent python -c \
  "import urllib.request; print(urllib.request.urlopen('http://gateway:8080/').status)"

# 4. No internet from agent_net either, because the network is internal.
docker compose -f deploy/compose.yaml exec agent python -c \
  "import socket; s=socket.socket(); s.settimeout(3); s.connect(('1.1.1.1',443))"
```

Checks 1 and 2 must fail, and the failure is the result. Check 3 must succeed. Check 4 must fail.

From W03 onwards, every one of these failures is also logged as a `bypass_attempt` event with its
source container, and the console's boundary panel shows them. In the skeleton they fail at the
network layer only, because there is no gateway yet to log them.

W04 adds the mock bank and Mailpit on `data_net`. The bank is built from `deploy/bank.Dockerfile` and
keeps its SQLite log in the `bankdata` volume. Mailpit uses its stock MIT-licensed image. Only the
loopback ports `18410` (bank), `18425` (Mailpit SMTP) and `18426` (Mailpit API) are published by
default; the gateway reaches all three services by their internal names on `data_net`, while the
agent remains on `agent_net` only.


`gateway` and `agent` are stock `python:3.13-slim` images running `http.server` and `sleep`. They
exist so the networks, the dependency order and the boundary can be tested on day one. W03 replaces
the gateway, W05 replaces the agent, and W04 adds the bank, the outbox and Mailpit on `data_net`.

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
| `RB_OPS_BACKEND` | `slice` | `slice`, the four-agent demo world. The adapter over the real gateway follows W03's control API. |
| `RB_GATEWAY_CONTROL_URL` | `http://gateway:8080` | The gateway control API on `ops_net`, for the gateway adapter. |
| `RB_OPS_DISABLED_TOOLS` | empty | Comma list of tools to switch off; a switched-off tool leaves `tools/list`. |
| `RB_GLOBAL_LLM_SPEND_CAP` | `0` | Shared model budget in minor units; `0` allows no model spend. When used up, spending tools answer with a plain `limit_reached` note. |
| `RB_GLOBAL_LLM_SPEND_CURRENCY` | `USD` | 3-letter currency of the cap. |
| `RB_OPS_SYNC_TIMEOUT_S`, `RB_OPS_JOB_TIMEOUT_S`, `RB_OPS_UPSTREAM_TIMEOUT_S` | `8`, `300`, `5` | Deadlines for a sync tool, an async job and one upstream call. |
| `RB_OPS_MAX_RUNNING_JOBS`, `RB_OPS_MAX_QUEUED_JOBS` | `4`, `32` | Job concurrency caps; past them a tool answers with a plain `busy` note. |
| `RB_OPS_SLICE_SEED`, `RB_OPS_SLICE_INVOICES`, `RB_OPS_SLICE_VENDORS` | `2026`, `200`, `40` | The demo slice's G1 workload (`demo-seed-01`). |
| `RB_OPS_SLICE_BASELINE_INVOICES`, `RB_OPS_SLICE_INTERVAL_S`, `RB_OPS_SLICE_DRIVER` | `6`, `20`, `true` | Invoices processed at reset, seconds between new invoices, and whether the continuous workload runs. |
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

## Stated limit

Docker networking is a reachability control, not a sandbox for hostile code. Agents run no untrusted
binaries in our threat model; a host compromise or a malicious gateway is out of scope, and the
receipt says so rather than implying otherwise.
