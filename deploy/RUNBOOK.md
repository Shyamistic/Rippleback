# W30 public deployment runbook

This runbook is for the SEED judging endpoint. The first live date is **28 Nov 2026**. It
assumes a Linux VM running the repository's compose stack, with Caddy as the only public ingress.
No cloud account is touched by the preparation steps in this repository.

## Architecture and invariants

- The primary is a GCP Compute Engine VM. Use `e2-small` (2 vCPU, 2 GB) for the four-agent
  checkpoint or `e2-medium` (2 vCPU, 4 GB) for the eight-agent network.
- The standby is an AWS Lightsail instance. The default 2 GB `small_2_0` bundle is about US$12/month;
  `medium_2_0` is about US$24/month.
- The addendum's approximate GCP on-demand cost is US$13/month for `e2-small` and US$27/month for
  `e2-medium`, before disk, snapshots and egress. Compute-only totals are therefore about US$25 or
  US$39 per month for primary plus standby. Confirm current prices and credits before creation.
- Caddy is the only service with host ports. Production exposes 80 and 443, redirects HTTP to HTTPS,
  and proxies `/mcp` and `/healthz` to `ops` on the private `ops_net`.
- `caddy_data` persists Caddy's certificate store. Docker services use `restart: unless-stopped`,
  and `rippleback.service` starts the compose project after Docker and networking are ready.
- `agent_net`, `data_net` and `egress_net` from `deploy/compose.yaml` are retained. The agent joins
  only `agent_net`; it cannot resolve Postgres or ops and has no internet route. `public_net` is
  joined only by Caddy so Docker can publish 80 and 443. `ops_net` is internal.
- The overlay defaults to the checked-in read-only ops skeleton. Set `RB_OPS_IMAGE` to W29's image
  before the judged deployment. Do not present the skeleton as the full Kill Switch implementation.

## User decisions and handover

Before any cloud script is run, provide these decisions to the operator:

1. The GCP project id that has the hackathon credits.
2. The GCP region and zone, and confirmation of `e2-small` or `e2-medium` with its expected monthly
   cost.
3. The hostname: a DuckDNS subdomain and token, a paid domain with an A record, or acceptance of
   the `sslip.io` address derived from the static IP.
4. AWS credentials that can create Lightsail resources, or a Lightsail VM handover with its IP and
   SSH/console access. The AWS CLI token must be valid before the standby step.
5. The global LLM spend cap, or an explicit zero-spend scripted run. The cap is shared across judges.

Also have the repository URL available for the bootstrap script, the W29 image or build context, and
an operator email for UptimeRobot. Do not put any of these secrets in Git. Put `RB_PG_PASSWORD`, an
LLM key if the live gateway needs one, and other runtime values only in `deploy/.env` on each VM.

## 1. Prepare the VM and repository

The scripts never call `gcloud config set`, so they do not change the active gcloud account or
project. Every GCP command receives `--project "$GCP_PROJECT_ID"`. AWS commands receive an explicit
region and use the caller's existing credential chain.

### GCP primary

From the repository root on the operator workstation, set values in the shell, not in a committed
file. The create script requires the repository URL because the VM has no public SSH rule.

```bash
export GCP_PROJECT_ID='the-confirmed-credit-project'
export GCP_REGION='us-central1'
export GCP_ZONE='us-central1-a'
export GCP_MACHINE_TYPE='e2-small'       # e2-medium for eight agents
export GCP_REPO_URL='https://the-shared-repository-url/rippleback.git'
export GCP_REPO_REF='main'
export CONFIRM_GCP_CREATE='YES'
./deploy/prod/gcp/create-primary.sh
./deploy/prod/gcp/describe-primary.sh
```

The script creates a regional static external IP, a tagged firewall rule allowing only TCP 80 and
443 from the internet, and an Ubuntu 24.04 VM. It passes `bootstrap.sh` as the startup script. The
script does not open SSH; use the approved console/IAP handover if the VM needs manual access. If
manual IAP access is required, do not add a broad public SSH rule to the firewall.

The bootstrap installs Docker and the Compose plugin, clones the selected ref, copies
`deploy/.env.example` to `deploy/.env` with mode 600, installs the systemd unit, and enables it.
The startup unit will not start the stack until the environment file has been filled in.

On the VM, edit `/opt/rippleback/deploy/.env`:

```dotenv
RB_PG_PASSWORD=<generated-long-random-value>
RB_HOSTNAME=<the-final-hostname>
RB_CONTAINER_PREFIX=rb-prod
RB_CADDY_BIND_IP=0.0.0.0
RB_CADDY_HTTP_PORT=80
RB_CADDY_HTTPS_PORT=443
RB_TLS_MODE=production
RB_LETSENCRYPT_STAGING=true
RB_TLS_EMAIL=<optional-certificate-notification-email>
RB_OPS_IMAGE=<W29-image-or-the-skeleton-tag>
RB_GLOBAL_LLM_SPEND_CAP=<confirmed-cap-or-0>
```

Set any gateway-only provider keys in the same file. Keep them empty for the scripted rehearsal.
Do not commit or print this file.

### Hostname and TLS

For DuckDNS, register a subdomain and keep the token outside Git. Point it at the primary static IP:

```bash
export DUCKDNS_DOMAIN='registered-subdomain'
export DUCKDNS_TOKEN='<token-from-duckdns>'
export DUCKDNS_IP='<primary-static-ip>'
./deploy/prod/duckdns-update.sh
```

Wait for DNS to resolve before asking Caddy for a certificate. Use `RB_LETSENCRYPT_STAGING=true`
for the first DNS/TLS rehearsal. Once DNS and HTTP-01 are confirmed, set it to `false` and restart
only Caddy. Keep `caddy_data`; deleting the volume throws away the certificate cache and increases
rate-limit risk. `sslip.io` can be used instead when the user accepts its shared Let's Encrypt
registered-domain rate bucket.

### Start and inspect the primary

```bash
sudo systemctl enable --now rippleback.service
sudo systemctl status rippleback.service --no-pager
cd /opt/rippleback
docker compose --project-name rippleback-prod --env-file deploy/.env \
  -f deploy/compose.yaml -f deploy/prod/compose.yaml config --quiet
docker compose --project-name rippleback-prod --env-file deploy/.env \
  -f deploy/compose.yaml -f deploy/prod/compose.yaml ps
docker compose --project-name rippleback-prod --env-file deploy/.env \
  -f deploy/compose.yaml -f deploy/prod/compose.yaml logs --tail=100 caddy ops
curl --fail-with-body "https://${RB_HOSTNAME}/healthz"
```

A production certificate is valid only when the hostname resolves to this VM and the response is
served on port 443. A staging certificate is intentionally untrusted by normal browsers, so use
`curl --cacert` with the staging root or inspect the Caddy log during rehearsal.

## 2. Local rehearsal without cloud access

This uses only ports 18500 and 18501 and only containers named `rb-w30-*`. It uses Caddy's internal
certificate issuer, not a public CA, and the checked-in ops skeleton.

```powershell
$env:RB_PG_PASSWORD = 'local-only-rehearsal-value'
$env:RB_CONTAINER_PREFIX = 'rb-w30'
$env:RB_HOSTNAME = 'rippleback-w30.test'
$env:RB_CADDY_BIND_IP = '127.0.0.1'
$env:RB_CADDY_HTTP_PORT = '18500'
$env:RB_CADDY_HTTPS_PORT = '18501'
$env:RB_TLS_MODE = 'internal'
$env:RB_OPS_IMAGE = 'rb-w30-ops-skeleton:local'
docker compose -p rb-w30 --env-file deploy/.env -f deploy/compose.yaml -f deploy/prod/compose.yaml up -d --build
```

Use `curl.exe -k` because the internal certificate is not in the Windows trust store. Put valid JSON
in a temporary file so PowerShell does not strip JSON quotes:

```powershell
'{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}' |
  Set-Content -NoNewline deploy/.w30-payload.json
curl.exe -ksS --resolve rippleback-w30.test:18501:127.0.0.1 `
  -H 'Origin: https://rippleback-w30.test' -H 'Content-Type: application/json' `
  --data-binary '@deploy/.w30-payload.json' `
  -w "`nHTTP_STATUS=%{http_code}`n" https://rippleback-w30.test:18501/mcp
curl.exe -ksS --resolve rippleback-w30.test:18501:127.0.0.1 `
  -H 'Origin: https://judge.example' -H 'Content-Type: application/json' `
  --data-binary '@deploy/.w30-payload.json' `
  -w "`nHTTP_STATUS=%{http_code}`n" https://rippleback-w30.test:18501/mcp
Remove-Item deploy/.w30-payload.json
```

Both calls must return HTTP 200 with `tools`. The public hostname in `Host` and either matching or
foreign `Origin` must never produce 421 or 403. HTTP on port 18500 should return a 308 redirect to
HTTPS. Call a tool with `method: tools/call` and `params.name: get_system_health` as a second check.

Prove the boundary from the agent container:

```powershell
docker exec rb-w30-agent python -c "import urllib.request; print(urllib.request.urlopen('http://gateway:8080/').status)"
docker exec rb-w30-agent python -c "import socket; socket.gethostbyname('postgres')"
# The previous command must fail with name-resolution error.
docker exec rb-w30-agent python -c "import socket; socket.gethostbyname('ops')"
# The previous command must fail with name-resolution error.
docker exec rb-w30-agent python -c "import socket; socket.create_connection(('1.1.1.1',443), timeout=2)"
# The previous command must fail with network unreachable or timeout.
```

When the rehearsal is recorded, remove only this project and its volumes:

```powershell
docker compose -p rb-w30 --env-file deploy/.env -f deploy/compose.yaml -f deploy/prod/compose.yaml down --volumes
```

## 3. Update, reset and rollback

### Update

Take a database snapshot before a production update. Confirm the target commit and W29 image first.
The update script refuses a dirty checkout, checks out `origin/main`, and restarts the systemd unit:

```bash
sudo RIPPLEBACK_REPO_REF=main /opt/rippleback/deploy/prod/update.sh
```

For a registry image, set `RB_OPS_IMAGE` in `deploy/.env`, pull it, then recreate without building the
stub:

```bash
cd /opt/rippleback
docker compose --project-name rippleback-prod --env-file deploy/.env \
  -f deploy/compose.yaml -f deploy/prod/compose.yaml pull ops
docker compose --project-name rippleback-prod --env-file deploy/.env \
  -f deploy/compose.yaml -f deploy/prod/compose.yaml up -d --no-build ops caddy
```

Re-run the external MCP and health checks after every update.

### Reset

Use the `reset_demo_data` MCP tool for the known-state application reset. It must be idempotent and
must not remove the certificate or database volumes. For an infrastructure-only restart/recreate:

```bash
sudo /opt/rippleback/deploy/prod/reset.sh
```

The reset script keeps volumes. A database wipe is a separate, destructive operation and is not part
of routine judging; make and verify a snapshot before doing it.

### Rollback

Choose a known-good commit, stop writes if the live app requires it, and preserve the current logs
and database snapshot. Then run:

```bash
sudo RIPPLEBACK_ROLLBACK_REF='<known-good-commit>' \
  /opt/rippleback/deploy/prod/rollback.sh
```

The script refuses a dirty checkout and restarts the compose unit. Verify `/healthz`, `tools/list`,
and one read tool before reopening the judging URL.

## 4. Monitoring and standby

### UptimeRobot setup

Create one UptimeRobot HTTPS monitor after the hostname has a valid production certificate:

1. Create an account owned by the team, then choose **Add New Monitor**.
2. Type: **HTTP(s)**. Friendly name: `Rippleback MCP health`.
3. URL: `https://<hostname>/healthz`. Use the final hostname, never the IP or `/mcp` POST endpoint.
4. Interval: **5 minutes** on the free tier. Set the expected HTTP status to 200 and enable keyword
   checking for `"status":"ok"` if the plan exposes that option.
5. Add the team's email and optional Slack alert contact. Send a test alert and record its result.
6. Add a second certificate-expiry monitor only if it does not create a noisy duplicate alert.

The health URL is intentionally a plain, fast HTTP mirror. A brief gateway restart should be visible
as an outage, while Docker and systemd recover the stack. Do not put an API key or password in the
monitor URL.

### AWS Lightsail standby

Use a different cloud account from the primary where possible. The default is the 2 GB `small_2_0`
bundle. Set `AWS_REPO_URL` and use the guarded script after the AWS credential handover:

```bash
export AWS_REGION='ap-south-1'
export LIGHTSAIL_ZONE='ap-south-1a'
export AWS_REPO_URL='https://the-shared-repository-url/rippleback.git'
export LIGHTSAIL_BUNDLE_ID='small_2_0'
export CONFIRM_LIGHTSAIL_CREATE='YES'
./deploy/prod/aws/create-standby.sh
./deploy/prod/aws/describe-standby.sh
```

The script attaches a static IP and closes the public firewall before opening only TCP 80 and 443.
Fill a separate `deploy/.env` on the standby with the same application settings and the standby
hostname or failover hostname. Run the same compose health, boundary and external MCP checks. Create
an instance snapshot nightly, after verifying the database is consistent:

```bash
CONFIRM_LIGHTSAIL_SNAPSHOT=YES ./deploy/prod/aws/snapshot-standby.sh
```

Do not copy `.env` or provider keys through Git or an unencrypted shell transcript.

### Failover rehearsal

1. Confirm the standby is healthy and has the latest approved compose ref, image and database
   snapshot. Stop the continuous workload on the primary if W31 has landed.
2. Point the DuckDNS record at the standby static IP using `duckdns-update.sh`, or use a pre-issued
   standby hostname. Do not run both instances as writers for the same database.
3. Wait for DNS TTL and Caddy certificate readiness. For a new hostname, use the staging CA first;
   switch to production only after HTTP-01 succeeds.
4. From a network unrelated to the team, call `/healthz`, run MCP Inspector `tools/list`, and call
   `get_system_health` and one act/read tool. Confirm the certificate subject/SAN matches the hostname.
5. Record the failover start, DNS propagation, first healthy response and return-to-primary times.
6. Restore the DNS record to primary only after the primary has been rebuilt and its database state
   is authoritative. Repeat the external checks.

## 5. External acceptance and teardown

After the user authorizes cloud work and W29 is on `main`, verify from outside the development
machine. The Inspector CLI must use the public URL, not a local port:

```bash
npx -y @modelcontextprotocol/inspector --cli \
  https://<hostname>/mcp --transport http --method tools/list
npx -y @modelcontextprotocol/inspector --cli \
  https://<hostname>/mcp --transport http --method tools/call \
  --tool-name get_system_health
```

If the installed Inspector version presents different flags, run `npx -y @modelcontextprotocol/inspector --cli --help`
and use its equivalent URL/transport/method forms. Record the exact command and response. Repeat
from a second network. Check the certificate with a browser or:

```bash
openssl s_client -connect <hostname>:443 -servername <hostname> </dev/null 2>/dev/null \
  | openssl x509 -noout -subject -issuer -dates -ext subjectAltName
```

For reboot acceptance:

```bash
sudo reboot
# From an outside network, poll https://<hostname>/healthz until 200.
sudo systemctl status rippleback.service --no-pager
```

For teardown, first disable UptimeRobot and remove the DNS record. Then use explicit confirmations:

```bash
CONFIRM_TEARDOWN=YES sudo /opt/rippleback/deploy/prod/teardown.sh
CONFIRM_GCP_DELETE=YES ./deploy/prod/gcp/delete-primary.sh
CONFIRM_LIGHTSAIL_DELETE=YES ./deploy/prod/aws/delete-standby.sh
```

The teardown script keeps volumes unless `CONFIRM_DESTROY_DATA=YES` is also set. Release the GCP
static IP and firewall with the GCP script, release the Lightsail static IP with the AWS script, and
retain final snapshots and logs according to the team's submission policy.

## Evidence and handoff

Preparation report: `deploy/W30_REPORT.md`. It records the local TLS rehearsal, the 421/403 Host and
Origin check, the agent boundary failures, the absence of cloud actions, the eventual live URL and
external verification fields, cost, standby status and this runbook's operating summary.
