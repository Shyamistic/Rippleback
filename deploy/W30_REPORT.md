# W30 preparation report

**Status:** preparation and local rehearsal complete; cloud deployment is intentionally paused.

**Live URL:** none. No GCP, AWS, DNS, UptimeRobot or other cloud action was run. The user must
provide the go-ahead and the decisions listed in `deploy/RUNBOOK.md` before a live URL can exist.

## Files built

- `deploy/prod/compose.yaml`: production overlay. Caddy is the only published service, with ports
  80 and 443, persistent `caddy_data`/`caddy_config`, automatic TLS mode selection, `unless-stopped`
  restarts, and a private ops proxy network. The base agent, data and egress networks remain in the
  stack.
- `deploy/prod/Caddyfile.template` and `caddy-entrypoint.sh`: hostname variable, internal/staging/
  production ACME selection, and reverse proxy to `ops`.
- `deploy/prod/stub-ops/`: read-only MCP skeleton for the pre-W29 checkpoint and local rehearsal.
- `deploy/prod/bootstrap.sh` and `rippleback.service`: Ubuntu/Docker/repository bootstrap and boot-time
  Compose startup.
- `deploy/prod/update.sh`, `reset.sh`, `rollback.sh`, `teardown.sh`: guarded VM lifecycle actions.
- `deploy/prod/gcp/`: guarded primary create, describe and delete scripts. Creation sizes are
  `e2-small` for the four-agent slice or `e2-medium` for eight agents, reserves a static IP, and
  opens only TCP 80 and 443.
- `deploy/prod/aws/`: guarded Lightsail standby create, describe, snapshot and delete scripts. The
  default standby is the 2 GB `small_2_0` bundle with a static IP and only 80/443 open.
- `deploy/prod/duckdns-update.sh`: token-from-environment DNS update helper.
- `deploy/RUNBOOK.md` and the W30 additions to `deploy/README.md`: deployment, TLS, monitoring,
  update/reset/rollback/failover/teardown and user handover procedures.
- `deploy/.env.example`: names-only production and failover variables. No secret is committed.

## Local rehearsal evidence

The rehearsal used Compose project `rb-w30` and only containers named `rb-w30-*`. Caddy was bound to
`127.0.0.1:18500` and `127.0.0.1:18501`; the gateway and ops service had no host port. The ops
skeleton and Postgres became healthy, Caddy rendered `local_certs`, and `caddy validate` returned
`Valid configuration`. Caddy obtained an internal certificate for `rippleback-w30.test` from its
persistent local certificate store.

The following checks passed:

- `https://rippleback-w30.test:18501/mcp` with `Host: rippleback-w30.test` and
  `Origin: https://rippleback-w30.test` returned HTTP 200 and `tools/list`.
- The same `/mcp` request with `Origin: https://judge.example` returned HTTP 200 and `tools/list`.
  Neither request returned 421 or 403. This exercises the public-host/origin behavior that would
  otherwise trigger MCP SDK DNS-rebinding protection when a server binds loopback.
- `tools/call` for `get_system_health` returned HTTP 200 through Caddy. HTTP on port 18500 returned
  the expected 308 HTTPS redirect.
- From `rb-w30-agent`, `http://gateway:8080/` returned 200. `postgres` and `ops` did not resolve
  (`socket.gaierror: [Errno -3] Temporary failure in name resolution`), and a connection to
  `1.1.1.1:443` failed with `OSError: [Errno 101] Network is unreachable`.
- Rendered Compose configuration showed no gateway or ops host ports. The agent remained on
  `agent_net` only; Postgres remained on `data_net`; the gateway retained agent/data/egress and
  added only the private ops control network.

The local project is removed after this report is committed with the command in the runbook. It does
not touch containers, networks or volumes outside `rb-w30`.

## Live deployment and external verification

Not attempted. There is no live URL, external MCP Inspector result, public certificate result, reboot
result, UptimeRobot monitor, standby VM or failover record yet. Those fields are intentionally left
unclaimed until the user authorizes cloud work and W29's ops image is on `main`.

The eventual external check is:

```text
npx -y @modelcontextprotocol/inspector --cli https://<hostname>/mcp --transport http --method tools/list
npx -y @modelcontextprotocol/inspector --cli https://<hostname>/mcp --transport http --method tools/call --tool-name get_system_health
```

It must be run from a network unrelated to this machine, together with certificate SAN/expiry and
VM-reboot checks. The exact commands and failover rehearsal are in `deploy/RUNBOOK.md`.

## Cost and standby

Approximate compute-only monthly cost from the addendum is:

| Shape | Primary | Standby | Total before disk, snapshots and egress |
|---|---:|---:|---:|
| Four-agent checkpoint | GCP `e2-small`, about US$13 | Lightsail `small_2_0`, US$12 | about US$25/month |
| Eight-agent network | GCP `e2-medium`, about US$27 | Lightsail `small_2_0`, US$12 | about US$39/month |

Lightsail `medium_2_0` is about US$24/month if the standby needs 4 GB. The user must confirm the
actual credit coverage and current billing before provisioning. Standby status is **not created**;
the guarded scripts are ready and the AWS CLI token was not used.

## Runbook summary

1. Confirm the GCP project/region/VM size and cost, hostname choice, AWS handover, and global LLM
   spend cap.
2. Create the GCP VM with its static IP and 80/443-only firewall, bootstrap Docker/repository, fill
   `deploy/.env`, and start the systemd-managed production compose stack.
3. Use DuckDNS or the accepted `sslip.io` fallback, rehearse with Let's Encrypt staging, then switch
   to production certificates without deleting `caddy_data`.
4. Configure UptimeRobot for `https://<host>/healthz`, bring up the Lightsail standby and snapshots,
   then rehearse DNS failover and external MCP Inspector checks.
5. Use the guarded update/reset/rollback/teardown procedures and retain final logs/snapshots.
