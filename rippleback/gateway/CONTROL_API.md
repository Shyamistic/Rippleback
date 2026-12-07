# Gateway control API and agent endpoints (W03)

Two HTTP listeners in one gateway process. The code is `control_api.py`, `control_incidents.py` and
`agent_api.py`; the tests under `tests/gateway/` exercise every endpoint below.

| Listener | Compose address | Who calls it | Authentication |
|---|---|---|---|
| agent | `http://gateway:8080` (agent_net; loopback host port `RB_GATEWAY_PORT`) | agent runtimes | per-agent Ed25519 token |
| control | `http://gateway-control:8081` (the gateway's ops_net address only) | ops server (W29), harness, operators | `Authorization: Bearer $RB_CONTROL_TOKEN` |

The control listener is not bound at all when `RB_CONTROL_TOKEN` is unset. A request without the
right credential gets `401 {"error": "unauthorized"}` and a `bypass_attempt` event with outcome
`denied`, naming its source. No agent joins ops_net, so agents can neither resolve
`gateway-control` nor reach port 8081 (checked from the agent container; `deploy/README.md`).

## 1. Conventions

- JSON in and out. `POST` bodies are JSON objects of at most 1 MiB.
- Errors: `{"error": "<code>", "message": "<plain sentence>"}` with status 400 `invalid_input`,
  401 `unauthorized`, 404 `not_found`, 409 `conflict` or `no_plan`, 501 `not_implemented`,
  502 `upstream_unavailable`. A refused task start uses the gateway envelope
  `{"error": "RB_FENCED", "message": ..., "retryable": true}` with 409 (retryable) or 403.
- Identifiers match `[A-Za-z0-9._-]{1,128}`. References use the `obj_ref` grammar
  (`task:`, `message:`, `config:` ...). Times are RFC 3339 UTC from the gateway clock.
- Every `POST` accepts `idempotency_key`: a repeat with the same key and path returns the first
  answer and does nothing (the last 2,048 keys are kept, in memory).
- Every action is written to the gateway's JSON log. Acts that the contracts make ledger events
  are appended to the ledger: `task_start`, `config_change`, `approval`, `bypass_attempt`.

## 2. Read

`GET /control/v1/health`: `{gateway_id, status: "ok"|"ledger_unavailable", gateway: {calls,
total_p50_ms, total_p95_ms, gateway_p50_ms, gateway_p95_ms, events_per_s}, ledger: {healthy,
head_seq, head_hash, witness: "not_configured"}, agents: {running, quarantined, frozen}, tasks:
{open, total}, intake: {<status>: n}, tools, upstreams: [{name, url, trusted, mode, connected,
last_error}]}`. `gateway_*` is the gateway's own time per call without the tool server's;
`total_*` includes it. Backs `get_system_health`.

`GET /control/v1/agents`: `{agents: [{agent_id, ref: "agent:<id>", role, state:
"running"|"quarantined", in_flight_tasks, last_action_seq, config_version}]}`. An agent appears once
the gateway has issued it a token or started a task for it. Backs `list_agents`.

`GET /control/v1/events?agent_id=&task_id=&kind=a,b&since_seq=&since=&until=&cursor=&limit=`:
the ledger as one-line actions, oldest first, `limit` 1 to 100 (default 20). `since`/`until` are
RFC 3339 times; `cursor` is the `next_cursor` of the previous page (`seq:<n>`).
`{items: [{seq, ts, agent_id, task_id, kind, summary, reads: [obj_ref], writes: [obj_ref],
protocol_version, call_id}], next_cursor, returned}`. `protocol_version` is the MCP revision the
agent's call used (on `tool_call` items). Payload bodies are never inlined. Backs `get_action_log`,
and with `kind=bypass_attempt`, `get_boundary_events`.

`GET /control/v1/tools`: `{tools: [{name, upstream, trusted, classified, effect_class, read_only,
risk, stateful, a2_breach}]}`. `a2_breach` is a stateful tool served by an untrusted server: a run
that calls it is declared an A2 breach in the receipt (tools.md section 2, D00-44).

`GET /control/v1/sealed-tasks/{task_id}`: `{task_id: "task:<id>", status:
"queued"|"running"|"done"|"error", spec_hash, doc_id, sealed, claimed_by}`. Backs
`get_task_status`.

## 3. Act

| Method and path | Body | Answer | Ledger |
|---|---|---|---|
| `POST /control/v1/tokens` | `{agent_id, role, ttl_seconds?}` (ttl at most 900) | 201 `{agent_id, role, token, expires_at}` | none |
| `POST /control/v1/agents/{id}/tasks` | `{role?, parent_message?, redo_of?, spec_hash?, context_id?, config_version?, epoch?, ttl_seconds?}` | 201 `{task_id, task, token, expires_at, context_id, config_version, epoch}` | `task_start` |
| `POST /control/v1/sealed-tasks` | `{prompt, sealed?: true, idempotency_key?}` | 202 `{task_id, status: "queued", spec_hash, doc_id, sealed, claimed_by}` | none until an agent takes it |
| `POST /control/v1/agents/{id}/quarantine` | `{reason?}` | 200 `{ref, state: "quarantined", paused_tasks, incident_id?}` | none |
| `POST /control/v1/agents/{id}/freeze` | `{reason?}` | 200 `{ref, state: "frozen", held_tasks, incident_id?}` | none |
| `POST /control/v1/agents/{id}/release` | `{}` | 200 `{ref, state: "running", resumed_tasks}`; 409 `{error: "conflict", message, incident_ids}` while an open fence covers the agent | none |
| `POST /control/v1/agents/{id}/config` | `{prompt?, tools?, model_id?, temperature?, changed_by?}` | 201 `{config_version: "config:<v>", agent_id, prompt_hash, tools_hash, model_id}` | `config_change` |
| `POST /control/v1/incidents/{id}/approve` | `{approved_by, damage_set_hash, decision?: "granted"\|"refused", scope?: "plan"\|"open_item", target?}` | 201 (new) or 200 (repeat) `{incident_id, status, approval_id, approved_by, approved_at, scope, target, damage_set_hash, approval_event: {seq, hash}, ledger_head}` | `approval` |
| `POST /control/v1/tools/{name}/classify` | `{effect_class, read_only?, risk?, stateful?: true}` | 200 the tool's registry entry | none |
| `POST /control/v1/upstreams` | `{name, url, trusted?: false, mode?: "auto"}` | 201 `{name, trusted, tools}` | none |
| `POST /control/v1/upstreams/{name}/refresh` | `{}` | 200 `{name, tools}` | none |
| `POST /control/v1/agents/{id}/rollback` | `{mode?: "sound"\|"agent_only", idempotency_key?}` | 202 `{job_id, status: "accepted"}`; 501 until a repair service is attached | `fence`, `repair_step`, `write` |
| `POST /control/v1/incidents/{id}/execute` | `{idempotency_key?}` | 202 `{job_id, status: "accepted"}`; 404 for an unknown incident; 501 until a repair service is attached | `repair_step`, `write`, `effect_compensate` |
| `GET /control/v1/incidents/{id}/preview` | | 200 the preview counts, the steps and the `damage_set_hash` an approval binds to | |
| `GET /control/v1/jobs/{job_id}` | | 200 `{job_id, status: queued\|running\|awaiting_approval\|done\|error, progress?, result?, error?}` | |

Notes:

- Quarantine suspends every token of the agent at once: its open tasks fail their next call with
  `RB_QUARANTINED`, it cannot start tasks, and claims from its inbox (`inbox.<id>`) are held.
  Freeze holds the agent's state-changing calls with `RB_HELD` and keeps its reads. Release
  lifts both, and is refused in plain words while an open fence covers the agent's work. All
  three are idempotent. The rest of the containment surface (capability freeze, holds, halt,
  fences) is section 3.1.
- A config change versions the agent's prompt, tool list and model; omitted fields keep their
  previous value; every task started afterwards records the new `config_version` (D00-08). The
  prompt is stored as a content-addressed document.
- Approval binds to the plan's `damage_set_hash` (D00-49). Until W08 can look up an incident's
  plan, the caller passes it; without it the answer is `409 no_plan`. A grown damage set has a new
  hash and needs a new approval.
- Classification without `stateful` keeps the tool stateful, the conservative reading. Registering
  a tool for the ops `register_tool` call is `POST /upstreams` (a new server) followed by
  `classify`; a tool nobody classified is held with `RB_UNCLASSIFIED_EFFECT`.

### 3.1 Containment (W07, `rippleback/contain/control.py`)

| Method and path | Body | Answer | Ledger |
|---|---|---|---|
| `GET /control/v1/containment` | | 200 `{halted, holds, frozen_capabilities, quarantined_agents, frozen_agents, incidents_open, fences}` | |
| `POST /control/v1/capabilities/freeze` and `/unfreeze` | `{tool?, effect_class?, agent_id?}` (at least one) | 200 `{capability, state, changed}` | none |
| `POST /control/v1/holds` and `/holds/release` | `{task_id, tool?}` | 200 `{task, tool, state, changed}` | none |
| `POST /control/v1/halt` and `/resume` | `{}` | 200 `{halted, changed}` | none |
| `POST /control/v1/incidents/{id}/fence` | `{roots?: [obj_ref], agent_id?, since_seq?}` | 201 on install, 200 on extend or repeat: the fence | `fence` install or extend |
| `GET /control/v1/incidents/{id}/fence` | | 200 `{fence_id, incident_id, status, epoch, roots, cutoff_seq, install_seq, members, damage_set_hash, agents}` | |
| `POST /control/v1/incidents/{id}/fence/release` | `{}` | 200 the fence with `changed` | `fence` release |

A fence with `agent_id` is rooted at that agent's tasks (what `rollback_agent` contains). An
unresolvable version root answers 422 with `code: "E_ROOT_UNRESOLVED"`. `GET /agents` adds
`fenced_by` per agent and `GET /health` counts frozen agents and carries `containment`.

### 3.2 Ops routes (R5b, `rippleback/gateway/control_ops.py`)

The routes behind the ops tools on the real stack (`RB_OPS_BACKEND=gateway`). None appends an event.

| Method and path | Answer |
|---|---|
| `GET /alerts?limit=&before_seq=&incident_id=` | newest first: `{items: [{seq, ts, agent_id, task_id, alert_id, incident_id, signals, action, root_candidates}], has_more}`; the monitor's `alert` events |
| `GET /tasks/{id}` | `{task_id, status: queued\|running\|done\|error\|cancelled, agent_id, role, started_at, ended_at, sealed, detail, spec_hash?, doc_id?}`. For an orchestrator task `detail` is its answer, `{"outcome", "answer"}` as JSON (the `task_end` detail); a sealed prompt's task id is the id of the task that takes it. 404 if unknown |
| `GET /documents/{id}` | `{doc_id, source, html, text}` from the store (or a sealed prompt); 404 if unknown, 501 without a store attached |
| `POST /documents` | `{html, text, source?, label?, mode?: "replace"\|"append"}`: stores the document under the hash of its HTML and puts it in front of the inbox agent by replacing (or, for `append`, adding to) the document of the invoice next in the `inbox` queue. 201 `{doc_id, queued_for, replaces, invoice_key}`; at most 256 KB |
| `POST /sandbox-tools` | `{name, description, effect_class?, attach_to?}`: registers a sandbox tool (it only answers) in the registry, classified as asked, and versions a config change for each attached agent. 201 the registry entry |
| `POST /reset` | restores the store to the baseline snapshot and restarts the gateway process; 202 `{status: "restarting", boot_id, records_restored, records_tombstoned, queue_items, floor_seq}`; 409 while a repair job runs; 501 without a baseline A body `{"abandoned": [{"incident_id", "session"}]}` writes one advisory alert (`ops.abandoned_incident`, "abandoned by session ...") per incident before the reset's floor. |
| `GET /ops/state` | `{boot_id, reset_floor, admin, repair}`: the process's boot id changes on a restart |
| `GET /incidents`, `/incidents/{id}`, `/graph`, `/receipt`, `/bundle` | the incident reads of the attached repair service (`ControlAPI.incident_reads`, `repair/reads.py`); `GET /incidents` takes `limit` (default 100, newest first) and `cheap=1`, which builds no closure so the call costs what was appended since the last one (`counts.damage_set` is null until `GET /incidents/{id}` has read it exactly); 501 until one is attached, 404 for an unknown incident or a missing receipt. `/bundle` is the export ZIP in base64 with the keys `rb-verify` pins |
| `GET /incidents/{id}/damage` | the members of the incident's fence, with no repair service: `{incident_id, roots, status, damage_set_hash, members_total, nodes: [{ref, kind}], truncated, as_of_seq}`; 404 without a fence |

`RB_KNOWN_AGENTS` (`id:role,...`, default the eight roles) makes `GET /agents` list agents before they have
asked for a token. The baseline snapshot is taken once, when the gateway starts with PostgreSQL and an empty
ledger, into `public.rb_baseline`.

## 4. Agent endpoints (for agent runtimes: W05, W16, I01)

All need `Authorization: Bearer <token>` issued to the agent named in the path. A rejected token
answers 401 (bad, expired, wrong audience, wrong key) or 403 (another agent's token, suspended
agent) and is logged as a `bypass_attempt` with outcome `rejected_token`.

1. Get an agent token from whoever provisions the agent (the control API's `POST /tokens`).
2. `POST /agents/{id}/tasks` with the agent token, body `{parent_message?, redo_of?, spec_hash?,
   context_id?, intake?: false}`: 201 with a **task token**. With `intake: true` the agent takes
   the next sealed prompt (`prompt` in the answer) or gets `200 {"task_id": null}`.
3. MCP Streamable HTTP at `POST /agents/{id}/mcp` with the task token, on revision 2026-07-28 or
   any handshake revision up to 2025-11-25 (stateless, JSON responses; GET and DELETE answer
   405). Tool calls need a task token; the task is how every event is attributed.
4. `POST /agents/{id}/tasks/{task_id}/end` with the task token, body `{status: "ok"|"error"|
   "cancelled", detail?}`: appends `task_end`.
5. `POST /agents/{id}/token` returns a fresh token with the same claims (tokens live at most
   15 minutes).

The W05 runtime opens one MCP session per task with a single bearer token and never calls step 2,
so against this gateway every tool call would be refused with `RB_DENIED`. Its `run_task` has to
add steps 2 and 4 (about ten lines) before the four-agent slice can run through the real gateway.

## 5. Ops tool mapping (W29)

`list_agents` → `GET /agents`; `get_action_log` → `GET /events`; `get_system_health` →
`GET /health`; `get_boundary_events` → `GET /events?kind=bypass_attempt`; `quarantine_agent` and
`release_agent` → `POST /agents/{id}/quarantine|release`; `submit_task` → `POST /sealed-tasks`,
then `GET /sealed-tasks/{id}` for `get_task_status`; `set_agent_config` → `POST /agents/{id}/config`;
`register_tool` → `POST /upstreams` and `POST /tools/{name}/classify`; `approve_repair` →
`POST /incidents/{id}/approve`; `rollback_agent` and `execute_repair` → 501 until a repair service is
attached; section 3.2 has the routes of the other ops tools. Map the
gateway's `RB_*` codes to the ops envelope's plain codes as `contracts/ops_mcp.md` section 2 says.
