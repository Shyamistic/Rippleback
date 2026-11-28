# W30 public deployment runbook

This runbook covers the SEED judging endpoint. The first live date is **28 Nov 2026**. The
approved deployment is one AWS Lightsail primary in `ap-south-1` with a disposable, read-only ops
skeleton until W29 milestone A lands. There is no cross-cloud standby. A Lightsail snapshot and a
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
  `rippleback-primary.service` starts the skeleton compose project after Docker and networking are
  ready. A timer promotes the certificate from Let's Encrypt staging to production after DNS and
  `/healthz` work.
- The full overlay retains `agent_net`, `data_net` and `egress_net` from `deploy/compose.yaml`.
  The pre-W29 standalone skeleton has no agents or database because it is disposable; the local
  rehearsal proves the full overlay boundary. The W29 image and full stack replace the skeleton when
  milestone A is merged.
- The endpoint is authless by design. It has no hosted LLM, `RB_GLOBAL_LLM_SPEND_CAP=0`, no real
  money and no real email. The shared demo world and damage-set rollback defaults are W29 settings.

## User handover and safety gate

The go-ahead supplied for this run authorizes these exact settings:

- AWS profile: `rippleback`.
- Region: `ap-south-1` (Mumbai).
- Primary: one 4 GB `medium_2_0` instance, about US$24/month.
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

The repository has no configured Git remote in this checkout. The renderer therefore creates a
small self-contained user-data payload from the committed Caddy and read-only W29 skeleton files.
It installs Docker, creates `/opt/rippleback/deploy/.env`, installs systemd, and starts the standalone
skeleton. This is the permitted pre-W29 checkpoint, not a claim that W29's full server has shipped.

Find the current public IPv4 for the SSH firewall, without storing it in Git:

```powershell
$env:AWS_PAGER = ''
$sshIp = (curl.exe -fsS --max-time 10 https://checkip.amazonaws.com).Trim()
$sshCidr = "$sshIp/32"
```

Render the user-data and check its size. The output contains no AWS credential or application secret:

```powershell
& .\.venv\Scripts\python.exe deploy/prod/aws/render-primary-user-data.py `
  --output deploy/.w30-primary-user-data.sh
(Get-Item deploy/.w30-primary-user-data.sh).Length  # keep below the Lightsail user-data limit
```

Create only the named primary and static IP:

```powershell
$env:AWS_PAGER = ''
$env:AWS_PROFILE = 'rippleback'
$env:AWS_REGION = 'ap-south-1'
$env:LIGHTSAIL_SSH_CIDR = $sshCidr
$env:AWS_USER_DATA_FILE = (Resolve-Path deploy/.w30-primary-user-data.sh).Path
$env:CONFIRM_LIGHTSAIL_PRIMARY_CREATE = 'YES'
$null | bash deploy/prod/aws/create-primary.sh
```

The script creates `rippleback-primary`, waits for `running`, creates and attaches
`rippleback-primary-ip`, closes the default public rule set, and opens only TCP 80, TCP 443 and TCP
22 from `$sshCidr`. It prints the static IP and the derived hostname. It does not list or modify any
other resource.

The user-data startup does the following on the VM:

1. Installs Docker and the Compose plugin.
2. Extracts the committed Caddy template, entrypoint and stub ops server under `/opt/rippleback`.
3. Derives `rippleback-<ip-dashed>.sslip.io` from Lightsail instance metadata and writes a mode-600
   `deploy/.env` with TLS staging and a zero LLM cap.
4. Starts `rippleback-primary.service` with a standalone compose file. The ops service has no host
   port; only Caddy has 80 and 443.
5. Retries a timer that switches to the production ACME endpoint after the sslip.io name resolves to
   the VM and `/healthz` responds over HTTPS. The staging marker remains until that check succeeds.

Inspect only the two named resources:

```powershell
$null | bash deploy/prod/aws/describe-primary.sh
```

After the static IP is attached, compute the URL from the script output. Until the promotion timer
completes, use `curl -k` or the Let's Encrypt staging root. Do not copy any VM or profile key.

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

Use the MCP Inspector CLI against the public endpoint, not a local port:

```bash
npx -y @modelcontextprotocol/inspector --cli \
  https://rippleback-<ip-dashed>.sslip.io/mcp --transport http --method tools/list
npx -y @modelcontextprotocol/inspector --cli \
  https://rippleback-<ip-dashed>.sslip.io/mcp --transport http --method tools/call \
  --tool-name get_system_health
```

If the installed Inspector presents different flags, run `npx -y @modelcontextprotocol/inspector --cli --help`
and use the equivalent URL/transport/method options. Record the exact commands, HTTP status, tool
list and tool call. There must be no 401, 403, 421 or application 5xx response.

After W29 milestone A is merged, set `RB_OPS_IMAGE` to its image or replace the standalone skeleton
with the full `deploy/compose.yaml` plus `deploy/prod/compose.yaml` overlay. Keep `RB_HOSTNAME`,
Caddy ports, persistent certificate volume, authless transport and the zero LLM cap. Re-run all
external checks before presenting the endpoint.

## 3. UptimeRobot

Create the monitor yourself. No coding agent logs into UptimeRobot:

1. Create a team-owned free UptimeRobot account and choose **Add New Monitor**.
2. Type: **HTTP(s)**. Name: `Rippleback MCP health`.
3. URL: `https://rippleback-<ip-dashed>.sslip.io/healthz`. Never put a token or password in it.
4. Interval: **5 minutes**. Expect HTTP 200. If keyword checking is available, require
   `"status":"ok"`.
5. Add team email and optional Slack alerts. Send a test alert and record the result.
6. Disable the monitor before teardown or if the static IP changes. Recreate it after a hostname
   change.

## 4. Update, reset and rollback

### Update

Take a snapshot before changing the live skeleton. Once W29 is available, render a new user-data
payload from the merged `main`, then apply the image/compose update through the approved VM handover.
The current `rippleback-primary.service` is deliberately pinned to the standalone skeleton and has no
remote Git checkout to pull from.

For the full stack after W29 merges, the normal commands are:

```bash
cd /opt/rippleback
docker compose --project-name rippleback-prod --env-file deploy/.env \
  -f deploy/compose.yaml -f deploy/prod/compose.yaml config --quiet
docker compose --project-name rippleback-prod --env-file deploy/.env \
  -f deploy/compose.yaml -f deploy/prod/compose.yaml up -d --remove-orphans
```

Never put the AWS profile on the VM. Re-run `/healthz`, Inspector and certificate checks after every
update.

### Reset

Call the `reset_demo_data` MCP tool for the known-state application reset when W29 provides it. The
current skeleton's reset tool returns a clear read-only result and does not hold business state. An
infrastructure restart keeps certificate volumes:

```bash
sudo systemctl restart rippleback-primary.service
```

Do not remove `caddy_data` during a routine reset. A destructive database reset is not applicable to
the skeleton and requires a separately verified snapshot after the full stack lands.

### Rollback

Record the current image, logs and snapshot before changing it. Restore the previous committed user
data or W29 image through the approved VM handover, then restart `rippleback-primary.service` and
re-run health, Inspector and certificate checks. Do not use AWS credentials on the VM.

## 5. Snapshot recovery rehearsal

There is no second cloud standby and no cross-cloud failover rehearsal. After the first good public
deploy and production certificate, create one named snapshot:

```powershell
$env:AWS_PROFILE = 'rippleback'
$env:AWS_REGION = 'ap-south-1'
$env:CONFIRM_LIGHTSAIL_PRIMARY_SNAPSHOT = 'YES'
$null | bash deploy/prod/aws/snapshot-primary.sh
```

Record the returned `rippleback-primary-snapshot-<UTC>` name. Test restore using a temporary resource
whose name also starts with `rippleback-`:

```text
Create from the named snapshot in ap-south-1a as rippleback-restore-test-<UTC>.
Wait for running, open only 80/443 and current-IP/32 SSH if access is needed.
Check its systemd/Compose state and its sslip.io /healthz or MCP response from outside.
Delete the temporary restore-test instance immediately and release any temporary static IP.
```

The restore test proves the recovery artifact without creating a second always-on cloud. Record the
snapshot name, restore-test name, start/end times, health/MCP result and deletion confirmation in
`deploy/W30_REPORT.md`. Do not delete `rippleback-primary` or `rippleback-primary-ip` during this
rehearsal.

DuckDNS remains a later hostname switch. If selected, use `deploy/prod/duckdns-update.sh` with
`DUCKDNS_TOKEN` only in the operator environment, then wait for DNS and repeat the TLS checks.

## 6. Reboot and teardown

Verify boot recovery:

```bash
sudo reboot
# From an unrelated network, poll https://<host>/healthz until it returns 200.
sudo systemctl status rippleback-primary.service --no-pager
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
