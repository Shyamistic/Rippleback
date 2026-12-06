# W30 public deployment runbook

This runbook covers the SEED judging endpoint. The first live date is **28 Nov 2026**. The
approved deployment is one AWS Lightsail primary in `ap-south-1` running W29 milestone A's
read-only four-agent ops slice. There is no cross-cloud standby. A Lightsail snapshot and a
temporary restore test provide the recovery rehearsal instead.

## Scope and invariants

- Use only the named AWS CLI profile `rippleback`, only region `ap-south-1`, and only Lightsail
  resources whose names start with `rippleback-`. Do not use IAM, S3, EC2, Route 53, billing,
  budgets, Organizations or another region. Never put AWS credentials on the VM.
- The primary uses the 4 GB `medium_2_1` Lightsail bundle. The expected instance price is about
  **US$24/month**, with the current credit window covering approximately US$10 through 9 Dec. Confirm
  the current estimate before creation. Snapshots and transfer are extra.
- The public hostname is derived from the attached static IP: `rippleback-<ip-dashed>.sslip.io`.
  DuckDNS remains a documented later switch.
- Caddy is the only service with host ports. Production exposes 80 and 443, redirects HTTP to HTTPS,
  and proxies `/mcp` and `/healthz` to `ops` on the private `ops_net`.
- `caddy_data` persists Caddy's certificate store. Docker services use `restart: unless-stopped`.
  `rippleback.service` starts the full W29 compose project after Docker and networking are
  ready. A timer promotes the certificate from Let's Encrypt staging to production after DNS and
  `/healthz` work.
- The full overlay retains `agent_net`, `data_net` and `egress_net` from `deploy/compose.yaml`.
  W29's `ops` service joins only `ops_net`, has no host port, and uses `RB_OPS_ALLOWED_HOSTS=*`
  behind Caddy so public Host and Origin values never trigger 421 or 403.
- The endpoint is authless by design. It has no hosted LLM, `RB_GLOBAL_LLM_SPEND_CAP=0`, no real
  money and no real email. The shared demo world and damage-set rollback defaults are W29 settings.

## User handover and safety gate

The go-ahead supplied for this run authorizes these exact settings:

- AWS profile: `rippleback`.
- Region: `ap-south-1` (Mumbai).
- Primary: one 4 GB `medium_2_1` instance, about US$24/month.
- Firewall: 80 and 443 from anywhere; 22 only from the operator's current public IPv4 `/32`;
  nothing else.
- Hostname: `rippleback-<ip-dashed>.sslip.io` until a domain decision changes it.
- No second cloud. Take a snapshot after the first good deploy and test a temporary restore.
- No hosted LLM. Global spend cap is zero.

The scripts refuse another profile/region, names outside the `rippleback-` prefix, a different bundle,
or missing explicit confirmation. The AWS CLI wrapper sets `AWS_PAGER=''`, profile, region and finite
read/connect timeouts. It never prints credentials. The account is root-owned, so inspect every
command before running it.

## 1. Create and bootstrap the primary
Live state (29 Nov 2026): `rippleback-primary` (Ubuntu 24.04, `medium_2_1`, ap-south-1a) with static
IP `rippleback-primary-ip` = **35.154.156.136**, serving
`https://rippleback-35-154-156-136.sslip.io/mcp`. The user-data upload server in
`render-primary-user-data.py` never started on the VM, so the deploy path is SSH.

Create the instance and static IP (once) with `deploy/prod/aws/create-primary.sh` using any small
user-data file. It needs the Lightsail key pair `rippleback-primary-key`, whose private key stays
outside the repo (`%TEMP%\rb-w30-primary-rsa-*`). Port 22 is open only to this machine's public
IPv4. That address changes between sessions (the ISP NAT rotates it), so before any SSH step run:
```powershell
$ip = (curl.exe -4 -sS https://checkip.amazonaws.com).Trim()
$env:AWS_PAGER = ''
$null | aws lightsail open-instance-public-ports --instance-name rippleback-primary `
  --port-info "fromPort=22,toPort=22,protocol=tcp,cidrs=$ip/32" `
  --profile rippleback --region ap-south-1 --cli-read-timeout 30
```
Deploy (or update) the committed HEAD of the checked-out branch:
```powershell
.\deploy\prod\aws\ssh-deploy.ps1 -KeyPath <private-key-outside-repo> -StaticIp 35.154.156.136
```
The script ships `git archive HEAD` and `install-vm.sh`. The installer installs Docker, extracts to
`/opt/rippleback`, keeps any existing `deploy/.env` (it writes a mode-600 one on first run with the
sslip.io hostname, a random Postgres password and control token, `RB_OPS_ALLOWED_HOSTS=*`, LLM spend
cap 0, ACME staging), installs `rippleback.service` (compose up at boot) and the
`rippleback-promote-tls.timer`, which switches Caddy to the production Let's Encrypt CA after
`/healthz` answers over HTTPS. Containers use `restart: unless-stopped`. No AWS credential goes to
the VM.

Inspect only the two named resources: `$null | bash deploy/prod/aws/describe-primary.sh`.

## 2. TLS, health and external MCP checks

From a network unrelated to this development machine, run:

```bash
HOST='https://rippleback-<ip-dashed>.sslip.io'
curl --fail-with-body "$HOST/healthz"
```

The first response may use a staging certificate. Wait for the timer and check again without `-k`.
The final certificate must contain the exact sslip.io hostname and be served on port 443. HTTP must
redirect:

```bash
curl -sS -D - -o /dev/null "http://rippleback-<ip-dashed>.sslip.io/mcp"
```

Use MCP Inspector CLI against the public endpoint, not a local port. Run `tools/list`, then one
`tools/call` for every returned tool. For tools needing an id, use the value from `list_agents`/the
action log where available; otherwise use a deliberately missing id and record the clear plain error.
Do not invoke destructive actions with an unknown id except `reset_demo_data`, which is the approved
known-state reset.

```bash
URL='https://rippleback-<ip-dashed>.sslip.io/mcp'
npx -y @modelcontextprotocol/inspector --cli "$URL" --transport http --method tools/list
npx -y @modelcontextprotocol/inspector --cli "$URL" --transport http --method tools/call --tool-name list_agents
npx -y @modelcontextprotocol/inspector --cli "$URL" --transport http --method tools/call --tool-name get_agent --tool-arg agent_id=missing-agent
npx -y @modelcontextprotocol/inspector --cli "$URL" --transport http --method tools/call --tool-name get_action_log
npx -y @modelcontextprotocol/inspector --cli "$URL" --transport http --method tools/call --tool-name get_alerts
npx -y @modelcontextprotocol/inspector --cli "$URL" --transport http --method tools/call --tool-name get_system_health
npx -y @modelcontextprotocol/inspector --cli "$URL" --transport http --method tools/call --tool-name get_document --tool-arg doc_id=document:missing
npx -y @modelcontextprotocol/inspector --cli "$URL" --transport http --method tools/call --tool-name get_task_status --tool-arg task_id=missing-task
npx -y @modelcontextprotocol/inspector --cli "$URL" --transport http --method tools/call --tool-name get_task_result --tool-arg task_id=missing-task
npx -y @modelcontextprotocol/inspector --cli "$URL" --transport http --method tools/call --tool-name get_job --tool-arg job_id=job:missing
npx -y @modelcontextprotocol/inspector --cli "$URL" --transport http --method tools/call --tool-name quarantine_agent --tool-arg agent_id=missing-agent
npx -y @modelcontextprotocol/inspector --cli "$URL" --transport http --method tools/call --tool-name release_agent --tool-arg agent_id=missing-agent
npx -y @modelcontextprotocol/inspector --cli "$URL" --transport http --method tools/call --tool-name reset_demo_data
```

If the installed Inspector presents different flags, run `npx -y @modelcontextprotocol/inspector --cli --help`
and use the equivalent URL/transport/method options. Record the exact commands, HTTP status, every
tool result and the negotiated protocol. There must be no 401, 403, 421 or application 5xx response.

The current deployment already builds W29 from `deploy/ops.Dockerfile`. Keep `RB_OPS_IMAGE=rb-ops:local`,
`RB_OPS_ALLOWED_HOSTS=*`, `RB_OPS_BACKEND=simulation` (the slice plus the repair loop on a simulated
World; `install-vm.sh` rewrites an older `slice` value), and the zero LLM cap. When a later W29 image is
published, set `RB_OPS_IMAGE` to that image and use `docker compose ... pull ops` followed by
`up -d --no-build ops caddy`. Re-run all external checks before presenting the endpoint.

## 3. UptimeRobot

Create the monitor yourself. No coding agent logs into UptimeRobot:

1. Create a team-owned free UptimeRobot account and choose **Add New Monitor**.
2. Type: **HTTP(s)**. Name: `Rippleback MCP health`.
3. URL: `https://rippleback-35-154-156-136.sslip.io/healthz`. Never put a token or password in it.
4. Interval: **5 minutes**. Expect HTTP 200. If keyword checking is available, require
   `"status":"ok"`.
5. Add team email and optional Slack alerts. Send a test alert and record the result.
6. Disable the monitor before teardown or if the static IP changes. Recreate it after a hostname
   change.

## 4. Update, reset and rollback

### Update

Take a snapshot before changing the live W29 slice. The VM contains the uploaded merged checkout, so
an update runs `ssh-deploy.ps1` (section 1): it re-uploads the committed tree, keeps `deploy/.env`,
and restarts `rippleback.service`. For an image
published later, set `RB_OPS_IMAGE` and use:

```bash
cd /opt/rippleback
docker compose --project-name rippleback-prod --env-file deploy/.env \
  -f deploy/compose.yaml -f deploy/prod/compose.yaml config --quiet
docker compose --project-name rippleback-prod --env-file deploy/.env \
  -f deploy/compose.yaml -f deploy/prod/compose.yaml pull ops
docker compose --project-name rippleback-prod --env-file deploy/.env \
  -f deploy/compose.yaml -f deploy/prod/compose.yaml up -d --no-build ops caddy
```

Never put the AWS profile on the VM. Re-run `/healthz`, Inspector, every listed tool and certificate
checks after every update.

### Reset

Call the W29 `reset_demo_data` MCP tool for the known-state shared demo. It returns a job id; poll
`get_job` until complete. The reset does not remove certificate or database volumes. An infrastructure
restart keeps certificate volumes:

```bash
sudo systemctl restart rippleback.service
```

Do not remove `caddy_data` during a routine reset. The scripted slice has no real money, mail or
hosted LLM state.

### Rollback

Record the current image, logs and snapshot before changing it. Restore the previous uploaded W29
archive through the approved workstation handover, then restart `rippleback.service` and
re-run health, Inspector and certificate checks. Do not use AWS credentials on the VM.

## 4b. Crash resistance and the one-command fallback (R12)

Every service in `deploy/compose.yaml` plus `deploy/prod/compose.yaml` has `restart: unless-stopped`
(the one-shot `seed` excepted), a healthcheck and a `mem_limit`. The limits add up to about 3.1 GB, sized for the 4 GB VM (on an
8 GB VM they are still caps, so nothing needs changing); the OS and Docker keep the rest (`tests/deploy/test_prod_hardening.py`).
A restart policy only covers a container that exits, so the `watchdog` service restarts any container
Docker reports `unhealthy`, at most once a minute each, and logs one line per restart
(`docker logs rb-prod-watchdog`). It has the Docker socket and no network. Agent containers are checked
for their own health (the worker code loads), not the gateway's, so a gateway restart does not restart them.

### Fallback to the simulation, and back

If the real stack misbehaves while a judge is connected, flip only the ops server to the simulation. The
real stack keeps running, nothing is lost, and `/health` then says `backend: simulation` (the tools stay
up, and nobody can take the stand-in for the real stack):

```powershell
.\deploy\prod\fallback-to-simulation.ps1 -KeyPath C:\keys\lightsail.pem -HealthUrl https://<host>/health
.\deploy\prod\fallback-to-simulation.ps1 -KeyPath C:\keys\lightsail.pem -To gateway -HealthUrl https://<host>/health
```

It edits `RB_OPS_BACKEND` in `/opt/rippleback/deploy/.env` (the first run saves `.env.before-fallback`),
recreates only the `ops` container, waits for it to be healthy and prints the backend the public URL reports.
`-DryRun` prints the remote script and sends nothing; it needs no key and no AWS credential. It was run only
as a dry run in development, never against the VM.

## 5. Snapshot and restore
Snapshot taken after the first good deploy: `rippleback-primary-snapshot-202611291219`
(2026-11-29 12:19 UTC). To take another:
```powershell
$env:AWS_PAGER = ''; $a = '--profile','rippleback','--region','ap-south-1','--cli-read-timeout','30'
$n = 'rippleback-primary-snapshot-' + (Get-Date).ToUniversalTime().ToString('yyyyMMddHHmm')
$null | aws lightsail create-instance-snapshot --instance-name rippleback-primary --instance-snapshot-name $n @a
$null | aws lightsail get-instance-snapshot --instance-snapshot-name $n @a --query 'instanceSnapshot.state'
```
Restore, as tested (name must start with `rippleback-`):
```powershell
$r = 'rippleback-restore-test-' + (Get-Date).ToUniversalTime().ToString('yyyyMMddHHmm')
$null | aws lightsail create-instances-from-snapshot --instance-names $r --availability-zone ap-south-1a `
  --bundle-id medium_2_1 --instance-snapshot-name <snapshot> --key-pair-name rippleback-primary-key @a
# Immediately: close 22 to 0.0.0.0/0, open 22 to your /32 and 443 to all (close-/open-instance-public-ports).
```
The restored VM boots with the compose stack running. It has a new public IP, so to make it the live
endpoint after losing the primary: attach `rippleback-primary-ip` to it (`detach-static-ip` then
`attach-static-ip`), keeping the hostname. Without the static IP its certificate hostname will not
match; the test checked it with `curl --resolve rippleback-35-154-156-136.sslip.io:443:<new-ip>`.
Rehearsal result (2026-11-29): restore instance `rippleback-restore-test-202611291226` was running at
12:27 UTC; about 2 minutes later `rippleback.service` and the promote timer were active, all eight
containers were up and healthy, and `/healthz` returned 200 with the valid certificate. The instance
was deleted at 12:30 UTC and `get-instance` returned NotFound. `rippleback-primary` was untouched.

## 6. Reboot and teardown

Verify boot recovery:

```bash
sudo reboot
# From an unrelated network, poll https://<host>/healthz until it returns 200.
sudo systemctl status rippleback.service --no-pager
```

For teardown, disable UptimeRobot first, then delete only the named primary resources after retaining
the final snapshot and report:

```powershell
$env:AWS_PROFILE = 'rippleback'
$env:AWS_REGION = 'ap-south-1'
$env:CONFIRM_LIGHTSAIL_PRIMARY_DELETE = 'YES'
$null | bash deploy/prod/aws/delete-primary.sh
```

The delete script removes `rippleback-primary` and releases `rippleback-primary-ip`; it does not
list, modify or delete another project's resource. Keep or delete the named snapshot separately under
the same `rippleback-` prefix according to the team's retention decision.

## Local rehearsal evidence

The local rehearsal uses Compose project `rb-w30`, only ports 18500 and 18501, and only containers
named `rb-w30-*`. Caddy uses its internal issuer. Requests carrying the public test hostname and
both matching and foreign Origins return `/mcp` 200 with no 421/403. HTTP returns 308. The agent
reaches only `gateway`; Postgres and `ops` do not resolve and `1.1.1.1:443` is unreachable.

See `deploy/W30_REPORT.md` for the exact commands, output and live-deployment fields.
