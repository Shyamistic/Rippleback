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

## Credentials

`deploy/.env` is gitignored. `RB_PG_PASSWORD` has no default, so compose refuses to start without
it; that is deliberate, because a default password in a repository is how one ends up in production.
Provider, bank and mail keys belong to the gateway service and to no other container.

## Stated limit

Docker networking is a reachability control, not a sandbox for hostile code. Agents run no untrusted
binaries in our threat model; a host compromise or a malicious gateway is out of scope, and the
receipt says so rather than implying otherwise.
