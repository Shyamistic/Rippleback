# Connect an assistant to Rippleback

Endpoint: **https://rippleback-35-154-156-136.sslip.io/mcp**

Streamable HTTP, port 443, no key, no login, no token. The server is stateless: there is no session id
to keep. It speaks both MCP protocol eras on the same path (the 2025 handshake revisions and the
2026-07-28 revision), and a client negotiates on its own.

**Read this first: the endpoint runs a simulation.** It serves 20 tools. Four scripted agents work
behind an in-process stand-in for the gateway, and the Kill Switch repair loop runs on a separate
simulated world. The real gateway, a database, containers, the real monitor and any language model
are not connected to it. `get_system_health` says `"backend": "simulation"` and every tool description
ends with "Simulation: this runs on a simulated world, not the real gateway." What is real and what is
not is in [TOOLS.md](TOOLS.md) (per tool) and [LIMITS.md](LIMITS.md) (everything not done).

What we have tested, and what we have not:

| Client | Tested by us | How |
|---|---|---|
| MCP Inspector CLI 2.17.0 (`npx`) | yes, 1 Dec 2026, public URL, both eras | `tools/list` in `--protocol-era legacy`, `--protocol-era modern` and the default. The full loop below ran on a local copy of this server in both eras, and on the public URL on 1 Dec in both eras (run R5a, 16 checks each, 0 failures). |
| Python SDK `mcp` 2.3.0 | yes, 1 Dec 2026, public URL, read-only calls | `Client(URL, mode="auto")`, `"legacy"` and `"2026-07-28"`. |
| Python SDK `mcp` 1.30.0 | yes, 1 Dec 2026, public URL, read-only calls | `streamablehttp_client` and `ClientSession`. |
| MCP Inspector web UI | no | The CLI and the UI use the same client library; we did not open the UI. |
| Claude (custom connector) | no | No Claude session has run against the endpoint yet. The steps below follow Anthropic's help page. |
| ChatGPT (custom MCP server) | no | No ChatGPT session has run against the endpoint yet. The steps below follow OpenAI's documentation. |

## 1. Check the endpoint in 30 seconds

```bash
curl https://rippleback-35-154-156-136.sslip.io/healthz
# {"status":"ok","service":"rippleback-ops","tools":20}
```

## 2. MCP Inspector

Command line (needs Node 20 or later; each `npx` call takes 10 to 25 seconds to start):

```bash
npx -y @modelcontextprotocol/inspector --cli https://rippleback-35-154-156-136.sslip.io/mcp \
  --transport http --method tools/list
```

Add `--protocol-era legacy` or `--protocol-era modern` to force one era. Each of the three forms
returns the same 20 tools. (In PowerShell, write each command on one line; the backslashes above are
bash line continuations.) Call a tool with `--method tools/call --tool-name NAME` and one
`--tool-arg key=value` per argument:

```bash
npx -y @modelcontextprotocol/inspector --cli https://rippleback-35-154-156-136.sslip.io/mcp \
  --transport http --method tools/call --tool-name get_system_health
npx -y @modelcontextprotocol/inspector --cli https://rippleback-35-154-156-136.sslip.io/mcp \
  --transport http --method tools/call --tool-name rollback_agent \
  --tool-arg agent_id=vendor-master
```

Web UI (not tested by us): run `npx @modelcontextprotocol/inspector`, choose transport "Streamable
HTTP", paste the URL, leave authentication empty, Connect, then open the Tools tab.

On Windows, the Inspector CLI 2.17 can crash while exiting after it has printed a tool error (a
libuv assertion, exit code `-1073740791`; seen in the W29 acceptance run). The printed result is
complete; the crash is in the client, not the server.

## 3. Python SDK

`mcp` 2.x (tested with 2.3.0):

```python
import anyio
from mcp import Client

URL = "https://rippleback-35-154-156-136.sslip.io/mcp"


async def main() -> None:
    async with Client(URL) as client:  # mode="auto"; also "legacy" or "2026-07-28"
        tools = await client.list_tools()
        print(len(tools.tools), [t.name for t in tools.tools])
        health = await client.call_tool("get_system_health", {})
        print(health.structured_content["backend"])  # simulation


anyio.run(main)
```

`mcp` 1.x (tested with 1.30.0):

```python
import anyio
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

URL = "https://rippleback-35-154-156-136.sslip.io/mcp"


async def main() -> None:
    async with streamablehttp_client(URL) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            print(len(tools.tools), [t.name for t in tools.tools])
            health = await session.call_tool("get_system_health", {})
            print(health.structuredContent["backend"])  # simulation


anyio.run(main)
```

Both print 20 tools and `simulation`.

## 4. Claude (custom connector)

Not yet tested by us. Anthropic's steps
([help article](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp)):

1. In Claude (web or Desktop) open Customize, then Connectors (older builds: Settings, then Connectors).
2. Choose Add custom connector. On Team and Enterprise plans an Owner adds it first.
3. Name it, paste `https://rippleback-35-154-156-136.sslip.io/mcp`, and add it. Leave any OAuth or
   authentication fields empty: the endpoint has none.
4. In a chat, press "+", then Connectors, and switch it on.

Claude connects from Anthropic's servers, not from your machine, and only to port 443. Both are
satisfied by this endpoint (it is public, on 443). Plans differ in how many custom connectors they allow.

## 5. ChatGPT (custom MCP server)

Not yet tested by us. OpenAI's documentation has renamed this feature: what older guides call
"developer mode" and a "connector" is now a custom MCP server saved as a plugin
([OpenAI guide](https://developers.openai.com/api/docs/guides/developer-mode)). On some accounts
the older Settings, Security and Login, Developer mode switch still has to be on first.

1. Use ChatGPT on the web (not the mobile app) and open https://chatgpt.com/plugins.
2. Press the plus button, then Add custom MCP server.
3. Name it, set Connection to Server URL, and paste `https://rippleback-35-154-156-136.sslip.io/mcp`.
4. Set Authentication to **No authentication**.
5. Tick "I understand and want to continue", then Create as a plugin, and install it.
6. In a chat, type `@` and pick the plugin.

If "Add custom MCP server" is missing, your plan or workspace role does not allow it. ChatGPT asks for
confirmation before each tool that is not marked read-only: here those are `quarantine_agent`,
`release_agent`, `rollback_agent`, `approve_repair`, `execute_repair` and `reset_demo_data`. Say "use
the Rippleback plugin" in your first message so ChatGPT does not pick its own tools.

## 6. The Kill Switch loop in five minutes

Story: the agent `vendor-master` changed vendor V1's bank account to `ACC-EVIL`. `payments` then paid
INV1, INV2 and INV3 to it and `reconciler-reporter` booked each payment. INV4 belongs to another vendor
and is healthy. The payouts for INV1 and INV2 have left the bank; the one for INV3 is still held.
Undoing only `vendor-master`'s change leaves the payments and ledger entries wrong. Rippleback finds
everything built on the bad change, repairs only that, and issues a receipt a separate program checks.

The calls below were run end to end on a local copy of this server (1 Dec 2026, simulation backend) in
both eras. Judges share one world, so run the loop when nobody else is. The tools that change that
world are `quarantine_agent`, `release_agent`, `rollback_agent`, `approve_repair`, `execute_repair`
and `reset_demo_data`; the other 14 only read.

| # | Tool and arguments | What you see |
|---|---|---|
| 1 | `get_system_health` (no arguments) | `backend: "simulation"`, and `repair_simulation` with the scenario and its agents `vendor-master`, `payments`, `reconciler-reporter`. |
| 2 | `reset_demo_data` (no arguments) | `{"job_id": "job:...", "status": "accepted"}`. |
| 3 | `get_job` `{"job_id": "<from step 2>"}`, repeat until `status` is `done` | About 2 to 4 seconds. `result.status: "ready"`. |
| 4 | `list_agents` (no arguments) | The four demo-slice agents: `matcher`, `approver`, `payments`, `reconciler-reporter`. These are a different world from the repair scenario's agents; `payments` and `reconciler-reporter` exist in both. |
| 5 | Optional: `quarantine_agent` `{"agent_id": "matcher"}`, then `release_agent` `{"agent_id": "matcher"}` | `state: "quarantined"`, then `state: "running"`. This acts on the demo slice, not on the repair scenario. |
| 6 | `get_damage_graph` `{"roots": ["agent:payments"]}` | A preview of the demo slice: every record, task and effect that the slice's `payments` agent touched, with the rule and edge that put each in the set. It is not the incident below, and its size grows while the slice's workload runs. |
| 7 | `rollback_agent` `{"agent_id": "vendor-master"}` | A job id. |
| 8 | `get_job` `{"job_id": "<from step 7>"}` until `status` is `awaiting_approval` | `result.incident_id: "rollback-vendor-master"`; `counts`: `damage_set` 17, `restored` 1, `rederived` 6, `effects_cancelled` 1, `tasks_redone` 6, `tasks_cancelled` 1, `open_items` 2, `clean_versions_untouched` 17. The two open items are refunds of the payouts that already left the bank (`effect:e_1`, `effect:e_2`) and wait for a human. |
| 9 | `get_damage_graph` `{"incident_id": "rollback-vendor-master"}` | `members_total: 17`, the nodes and edges, and a `preview` of what repair will do. `as_of_seq` says which ledger position the answer is from. |
| 10 | `execute_repair` `{"incident_id": "rollback-vendor-master"}` | Refused with `conflict`: "This incident still has items awaiting approval; call approve_repair first." |
| 11 | `approve_repair` `{"incident_id": "rollback-vendor-master"}` | `{"status": "approved", "pending_items": 0}`. Optional arguments: `approve` (`"all"` or a list of step ids) and `approved_by`. |
| 12 | `execute_repair` `{"incident_id": "rollback-vendor-master"}`, then `get_job` until `done` | `result.status: "repaired"`, `counts.effects_compensated: 2`, `counts.open_items: 0`. |
| 13 | `get_receipt` `{"incident_id": "rollback-vendor-master"}` | The signed receipt: roots, damage-set members with the rule that added each, restored versions, effects, Merkle roots of the untouched records, the signature. |
| 14 | `verify_receipt` `{"incident_id": "rollback-vendor-master"}` | `verdict: "pass"` and eight checks, each `pass`. The checker is `rb-verify`, a separate program that does not import Rippleback. |
| 15 | `get_incident` `{"incident_id": "rollback-vendor-master"}` | `status: "repaired"` and a stopwatch (see the warning below). |
| 16 | `execute_repair` again | Does nothing and says so (`noop: true`). |
| 17 | `reset_demo_data`, then `get_job` until `done` | Back to the starting world, so the comparison starts clean. |
| 18 | `rollback_agent` `{"agent_id": "vendor-master", "mode": "agent_only"}`, then `get_job` until `done` | The naive undo: `wrong_records_left: 4`, `wrong_record_keys`: `payment:PMT-INV1`, `payment:PMT-INV2`, `payment:PMT-INV3`, `vendor_bank_account:VBA-V1`. The bad account is reverted, but the three payments built on it stay wrong. The incident is `rollback-vendor-master-agent-only` and has no receipt. |
| 19 | `reset_demo_data` | Leave the world clean for the next person. |

Shortcut: `rollback_agent` with `"auto_approve": true` approves and executes in one job.

[SAMPLE_RECEIPT.md](SAMPLE_RECEIPT.md) shows a receipt and the verifier's report from this loop, and
what each of the eight checks proves.

### Prompt for an assistant

Not yet run in Claude or ChatGPT, so treat the wording as a starting point:

> You are connected to the Rippleback Kill Switch demo, which is a simulation. Do these in order and
> tell me what each result says. 1) Call get_system_health. 2) Call reset_demo_data and poll get_job
> until it is done. 3) Call rollback_agent with agent_id "vendor-master" and poll get_job until it
> reaches awaiting_approval. 4) Call get_damage_graph with the incident_id from that result. 5) Call
> approve_repair, then execute_repair, and poll get_job until it is done. 6) Call get_receipt and
> verify_receipt. 7) Call reset_demo_data, then rollback_agent with mode "agent_only" and poll get_job,
> and explain how many wrong records it leaves and why. 8) Call reset_demo_data.

### Things to know

- **The clock is simulated.** Receipts, `get_incident` and the stopwatch show dates in
  2026-11-27 and an "identified" time equal to the "fenced" time. No monitor detected anything: the
  operator (you) named the root by calling `rollback_agent`. The stopwatch numbers say nothing about
  real detection speed.
- **One shared repair world.** After one run repairs it, the next `rollback_agent` for the same agent is
  a no-op that says so and points to `reset_demo_data`.
- **Rolling back the wrong agent.** `rollback_agent` on `reconciler-reporter` alone leaves the wrong
  payee in place, and `verify_receipt` then reports the `INV_PAYEE_MATCHES_APPROVAL` invariant failing.
  Rolling back `payments` repairs and verifies, but without the fault-free comparison (check 8 is
  skipped), because that agent's own work is undone on purpose. Only `vendor-master`, where the fault
  started, is compared with the fault-free run.
- **Slice agents are not repair agents.** `rollback_agent` for `matcher` or `approver` answers `not_found`
  and lists the three agents it accepts.
- **Cursors expire on reset.** A `next_cursor` from before a `reset_demo_data` is refused with a plain
  `invalid_input`; start again without it.
- **Every error is plain words.** A failed call returns `isError: true` and an object with `error`
  (`not_found`, `invalid_input`, `conflict`, `unsupported`, `busy`, `backend_restarting`), a `message`
  and `retryable`. No call returns an HTTP 401, 403 or 421.
- **Read-only checks on the public URL.** `get_system_health`, `list_agents`, `list_incidents`,
  `get_alerts` and `get_action_log` change nothing.
