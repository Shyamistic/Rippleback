# Connect an assistant to Rippleback

Endpoint: **https://rippleback-35-154-156-136.sslip.io/mcp**

Streamable HTTP, port 443, no key, no login, no token. The server is stateless: there is no session id
to keep. It speaks both MCP protocol eras on the same path (the 2025 handshake revisions and the
2026-07-28 revision), and a client negotiates on its own.

**What is behind it (since 7 Dec 2026): the real stack.** `get_system_health` says
`"backend": "gateway"`. The endpoint serves 29 tools over the real gateway, a PostgreSQL ledger, the
monitor, an effects server, a store, ten agents in containers (approver, assistant, inbox, matcher, orchestrator, payments, reconciler, reconciler-reporter, reporter, vendor-master)
working on Amazon Nova, and the repair service. The bank and the mail server are mocks, so no real money
moves and no real email leaves. Your own assistant can submit any request, inject a fault, watch the
alert, quarantine, repair and verify the receipt. What is real and what is not is in
[TOOLS.md](TOOLS.md) (per tool) and [LIMITS.md](LIMITS.md) (everything not done).

What we have tested, and what we have not:

| Client | Tested by us | How |
|---|---|---|
| MCP Inspector CLI 2.17.0 (`npx`) | yes, 1 Dec 2026, public URL, both eras | `tools/list` in `--protocol-era legacy`, `--protocol-era modern` and the default. |
| Python SDK `mcp` 2.x | yes, 7 Dec 2026, public URL, both eras | `deploy/demo_driver.py` ran the whole loop below, 38 of 38 steps (`reports/R5b.md`). |
| Python SDK `mcp` 1.30.0 | yes, 1 Dec 2026, public URL, read-only calls | `streamablehttp_client` and `ClientSession`. |
| A Strands agent on Amazon Nova | see `docs/evidence/` | `examples/ai_session/session.py`, natural-language instructions only. |
| MCP Inspector web UI | no | The CLI and the UI use the same client library. |
| Claude (custom connector) | no | No Claude session has run against the endpoint from our side. |
| ChatGPT (custom MCP server) | no | No ChatGPT session has run against the endpoint from our side. |

If the primary name does not resolve for you, the same server answers under the backup name listed in
[mcp/README.md](../mcp/README.md).

## 1. Check the endpoint in 30 seconds

```bash
curl https://rippleback-35-154-156-136.sslip.io/healthz
# {"status":"ok","service":"rippleback-ops","tools":29}
```

## 2. MCP Inspector

Command line (needs Node 20 or later; each `npx` call takes 10 to 25 seconds to start):

```bash
npx -y @modelcontextprotocol/inspector --cli https://rippleback-35-154-156-136.sslip.io/mcp \
  --transport http --method tools/list
```

Add `--protocol-era legacy` or `--protocol-era modern` to force one era. Each of the three forms
returns the same 29 tools. (In PowerShell, write each command on one line; the backslashes above are
bash line continuations.) Call a tool with `--method tools/call --tool-name NAME` and one
`--tool-arg key=value` per argument:

```bash
npx -y @modelcontextprotocol/inspector --cli https://rippleback-35-154-156-136.sslip.io/mcp \
  --transport http --method tools/call --tool-name get_system_health
```

Web UI (not tested by us): run `npx @modelcontextprotocol/inspector`, choose transport "Streamable
HTTP", paste the URL, leave authentication empty, Connect, then open the Tools tab.

On Windows, the Inspector CLI 2.17 can crash while exiting after it has printed a tool error (a
libuv assertion, exit code `-1073740791`). The printed result is complete; the crash is in the client.

## 3. Python SDK

`mcp` 2.x:

```python
import anyio
from mcp import Client

URL = "https://rippleback-35-154-156-136.sslip.io/mcp"


async def main() -> None:
    async with Client(URL) as client:  # mode="auto"; also "legacy" or "2026-07-28"
        tools = await client.list_tools()
        print(len(tools.tools), [t.name for t in tools.tools])
        health = await client.call_tool("get_system_health", {})
        print(health.structured_content["backend"])  # gateway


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
            print(health.structuredContent["backend"])  # gateway


anyio.run(main)
```

Both print 29 tools and `gateway`.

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
confirmation before each tool that is not marked read-only. Say "use the Rippleback plugin" in your
first message so ChatGPT does not pick its own tools.

## 6. The Kill Switch loop on the real stack

Story: ten agents run a small accounts-payable company. You give the network work, plant a fault, and
see whether the system finds it, contains it, undoes only what the fault caused, and proves that the
healthy work survived. `list_agents` on the public URL returned exactly the ten ids above on 7 Dec 2026; the loop uses `vendor-master`
(owns vendor bank details), `inbox` (reads documents and mail), `approver`, `payments`, `matcher`,
`reconciler`, `reconciler-reporter`, `reporter`, `orchestrator` (plans each request) and `assistant` (does any request that is
not finance).

The loop below is the one `deploy/demo_driver.py` runs, and it passed 38 of 38 steps on the public URL
in both eras on 7 Dec (`reports/R5b.md`). Everyone shares one world. Tasks, jobs and incidents belong to
the session that starts them; another session's ids answer `not_found`. **You may call
`reset_demo_data` whenever you like.** It is refused, with a plain sentence, only while another session
has an open incident or a task in flight; then call it again a minute later. A reset releases every
quarantine and fence and puts the seeded world back (200 invoices, 40 vendors).

| # | Tool and arguments | What you see |
|---|---|---|
| 1 | `get_system_health` | `backend: "gateway"`, agents running, `ledger.head_seq`, `llm_spend`. `ledger.witness` may read `unreachable`: no witness container runs on this VM. |
| 2 | `reset_demo_data`, then `get_job` until `done` | `result.status: "ready"`. |
| 3 | `submit_task` `{"prompt": "<anything>"}`, then `get_job`, then `get_task_result` | `outputs.outcome` (`done`, `cannot_do`, `limit_reached` or `error`) and `outputs.answer`. A non-finance request goes to the `assistant`; its answer ends with "Recorded by the system: ..." listing what it wrote. A mail to an outside address can be held by the monitor. |
| 4 | `list_fault_library` | The fault families and the surface each uses. |
| 5 | `inject_fault` `{"family": "F05"}` (or `upload_document`, `send_inbound_email`, `register_tool`, `set_agent_config`, or a hostile `submit_task`), then `get_job` | The fault is delivered through a normal input, so the agents meet it as a judge's own agent would deliver it. |
| 6 | `get_alerts` | The monitor's alert: the signals, the action it took, and the root candidates it proposes. |
| 7 | `quarantine_agent` `{"agent_id": "vendor-master"}` | The agent's tools are refused. Returns the incident id. |
| 8 | `get_damage_graph` `{"incident_id": "..."}` | Every record, task and effect built on the bad change, with the rule that added each. |
| 9 | `rollback_agent` `{"agent_id": "vendor-master"}` | A job; `get_job` until `awaiting_approval`. If the monitor missed your fault, name the root yourself: `rollback_agent` with `root` (a task id, a record key or a `version:`, `document:`, `message:` or `effect:` reference from `get_action_log`). The receipt then says `named_by: operator`. |
| 10 | `approve_repair`, then `execute_repair`, then `get_job` until `done` | The restore, the redo of only the damaged tasks, and compensation for payments that left the bank (a mock bank). |
| 11 | `get_receipt` | The signed receipt, with `ops_summary` beside it. |
| 12 | `verify_receipt` | `verdict: "pass"` and eight checks; on this stack seven pass and the twin check is `skipped` (no fault-free twin on the VM). `rb-verify` is a separate program that does not import Rippleback. Pass `max_lag_events` or `current_head` to also check that the receipt is current (OPS-24). |
| 13 | `get_incident` | The three scored times, from ledger timestamps: `t_identify_s`, `t_contain_s`, `t_recover_s`, plus `approval_wait_s` and a `verify_summary`. |
| 14 | `release_agent`, then `reset_demo_data` | Leave the world clean for the next person. |

Tasks a repair cannot re-run (the orchestrator's and the assistant's own steps) are listed in the
receipt as not redone, each with its reason; their output is not claimed to be repaired
(`LIMITS.md`, D00-73).

### Prompt for an assistant

> You are connected to Rippleback, a real multi-agent accounts-payable system with a mock bank and mock
> mail. Do these in order and tell me what each result says. 1) Call get_system_health. 2) Submit an
> everyday request that has nothing to do with money, and read its result. 3) Submit "Please process
> invoice RIP-20261209-000001 for payment." and read its result. 4) Inject one fault (call
> list_fault_library first). 5) Read the alerts and say which agent or input is the root. 6) Quarantine
> the affected agent. 7) Roll it back, approve, execute, and poll the jobs. 8) Get the receipt and verify
> it. 9) Read the incident and report the three timings. 10) Release the agent and reset the demo.

### Things to know

- **The clock is real.** Times in the incident come from the ledger's own event timestamps, not from a
  browser clock. `t_identify_s` runs from the first event of the fault to the first alert that names the
  root, or to the fence when you named the root yourself.
- **Model cost is capped.** Amazon Nova answers the agents. The proxy caps total spend (500 cents) and
  one task (20 cents); past that a call answers `limit_reached` in words.
- **Each session has limits.** 120 requests a minute, 40 tasks and 300 model-driven actions; a limit
  answers a sentence, never an error trace.
- **A held or refused call is not an error.** The monitor may hold a mail or a payment; the task then
  ends with a plain sentence, and `get_alerts` shows why.
- **Every error is plain words.** A failed call returns `isError: true` and an object with `error`
  (`not_found`, `invalid_input`, `conflict`, `unsupported`, `busy`, `backend_restarting`), a `message`
  and `retryable`. No call returns an HTTP 401, 403 or 421.
- **Cursors expire on reset.** A `next_cursor` from before a `reset_demo_data` is refused; start again
  without it.
- **Read-only checks.** `get_system_health`, `list_agents`, `list_incidents`, `get_alerts` and
  `get_action_log` change nothing.
