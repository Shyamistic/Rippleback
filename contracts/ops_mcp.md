# contracts/ops_mcp.md — the public ops MCP endpoint SEED's assistant connects to

Owner: Shyam. Frozen once W29 starts. Implemented by W29 (ops server); consumed by SEED's AI assistant, MCP Inspector, and the demo driver. The ops server is a Streamable HTTP MCP server that fronts the private gateway. It exposes one tool per app action and must work with no login, key or token and no permission errors (SEED rules 1–3).

## 1. Transport, protocol and statelessness

- **Transport:** MCP Streamable HTTP only. The public path is `/mcp` (SEED rule 4). No stdio, no bare SSE endpoint; the SDK answers legacy clients on the same POST path.
- **Protocol revisions:** built on MCP Python SDK 2.3.0, which speaks the modern stateless revision `2026-07-28` and negotiates the legacy handshake revisions through `2025-11-25` on the same endpoint (`mcp_types/version.py`: `MODERN_PROTOCOL_VERSIONS=("2026-07-28",)`, `HANDSHAKE_PROTOCOL_VERSIONS` through `2025-11-25`). Run the server with `stateless_http=True` and `json_response=True`. Log the negotiated revision per call (reuse `tool_call.protocol_version`).
- **Stateless:** no session id, no server-side per-connection state. Anything that must persist across calls (a job, a per-session world, a repair awaiting approval) is a **server-minted handle returned in a result and passed back as an ordinary tool argument** (`job_id`, `session_id`, `incident_id`). This matches the 2026-07-28 model and lets any number of judges share the endpoint behind a plain load balancer.
- **No auth:** authentication type `none`. The server never returns 401 or 403, never gates a tool, never blocks by IP or country.

## 2. Result and error envelope

Every tool returns MCP `structuredContent`. On success it is the tool's data object. On a handled failure it is:

```json
{ "error": "<code>", "message": "<plain sentence>", "retryable": <bool> }
```

- Codes are lowercase words, not HTTP status and not raw gateway codes: `not_found`, `invalid_input`, `busy`, `backend_restarting`, `limit_reached`, `fenced`, `held`, `quarantined`, `conflict`, `unsupported`. Each carries a plain message, e.g. `"No agent with id 'payments-2'. Call list_agents for the current names."`
- A tool **never** throws to the client, never returns an HTTP error for an application condition, and never hangs: every upstream call is wrapped with a timeout; on timeout or upstream fault it returns `{ "error": "backend_restarting", "message": "The demo backend is busy restarting; try again in a few seconds.", "retryable": true }`.
- Gateway internals are translated to plain language: `RB_FENCED`→`fenced` ("That record is held while a repair is in progress; it will be readable again shortly."), `RB_HELD`→`held` (informational, not an error), `RB_DENIED` from a spend cap or invariant → `limit_reached` or `invalid_input` with a plain reason, never a permission error.
- Read tools set the `readOnlyHint` annotation `true` so assistants run them without a confirmation prompt; write tools omit it (ChatGPT and Claude then ask the judge to confirm a write, which is the behaviour we want). No tool sets `openWorldHint` — the world is a bounded private sandbox. `rollback_agent`, `execute_repair` and `reset_demo_data` set `destructiveHint` `true`.

## 3. Conventions shared by all tools

- **Pagination:** every list tool accepts `{ "cursor": string|null, "limit": integer }` (default `limit` 20, max 100) and returns `{ "items": [...], "next_cursor": string|null, "returned": integer }`. Cursors are opaque seq-based strings. Outputs are bounded so a single result never exceeds ~60,000 characters, well under the ~150,000-character result ceiling Claude's client documents [V 27 Nov 2026] and ChatGPT's smaller limits.
- **Object references:** the `obj_ref` grammar of `events.schema.json` (`version:`, `document:`, `message:`, `effect:`, `task:`, `config:`, `queue_item:`), plus `agent:<id>`, `incident:<id>`, `job:<id>`, `session:<id>`.
- **Money:** integer minor units plus a 3-letter ISO currency, as in `tools.md`. Times are RFC 3339 UTC.
- **Idempotency:** every write tool accepts an optional `idempotency_key`; a repeat with the same key returns the same result and performs the action once. `quarantine_agent`, `release_agent` and `approve_repair` are naturally idempotent (acting on an already-quarantined agent returns `ok` with current state).
- **Latency classes:** `sync` tools answer in one response and target p95 < 3 s. `async` tools do work that can exceed ~30 s (agent runs, redo, cross-strategy forks); they return `{ "job_id": "job:...", "status": "accepted" }` at once and the judge polls `get_job` (SEED rule 6).
- **Limits that never look like permission errors:** a global LLM spend cap shared across all judges (enforced at the LLM proxy, W18); a concurrency cap on async jobs; body-size and page-size caps. When a cap is hit the tool returns a successful result carrying a plain `limit_reached`/`busy` note and, for jobs, a `retry_after_seconds`, never an HTTP 429/403.
- **Sessions:** an optional `session_id` argument selects a per-judge world when per-session isolation is enabled (addendum section 7, decision D-OPS-1). When omitted, calls act on the one shared demo world. `reset_demo_data` can mint a fresh `session_id`.

## 4. Observe tools (sync unless noted; `readOnlyHint: true`)

**`list_agents`** — List every agent, its role, and whether it is running, quarantined or frozen. Use this first to learn the exact agent ids.
Input: `{ "session_id?": string }`.
Output: `{ "agents": [ { "ref": "agent:payments", "role": "payments", "state": "running|quarantined|frozen", "in_flight_tasks": int, "last_action_seq": int } ] }`.
Errors: none expected. Limits: bounded (≤ ~12 agents).

**`get_agent`** — Show one agent's detail: current config version, recent tool calls, holds against it.
Input: `{ "agent_id": string, "session_id?": string }`. Output: `{ "ref", "role", "state", "config_version", "recent": [ {seq, tool, decision} ], "holds": [...] }`. Errors: `not_found`.

**`get_action_log`** — The ledger of actions: who did what, which versions were read and written, in order. Filter by agent, task, incident or kind; page with the cursor.
Input: `{ "agent_id?": string, "task_id?": string, "incident_id?": string, "kind?": string, "since_seq?": int, "cursor?": string, "limit?": int, "session_id?": string }`.
Output: `{ "items": [ { "seq", "ts", "agent": "agent:...", "task": "task:...", "kind", "summary": "plain one line", "reads": ["version:..."], "writes": ["version:..."], "protocol_version" } ], "next_cursor", "returned" }`. Payload bodies are never inlined here; use `get_document` for a body. Errors: `invalid_input` (bad filter). Latency: sync.

**`get_alerts`** — Current and recent alerts: the signals that fired, the suspected root, and what containment happened. Page with the cursor.
Input: `{ "incident_id?": string, "cursor?": string, "limit?": int, "session_id?": string }`.
Output: `{ "items": [ { "alert_id", "ts", "signals": [ {detector, strength, detail} ], "action": "none|hold|quarantine|freeze|halt", "root_candidates": [ {ref, basis} ], "incident_id" } ], "next_cursor", "returned" }`.

**`get_system_health`** — One snapshot a judge can trust: gateway p50/p95 latency, events per second, ledger head hash, witness status, agents by state, open incidents, demo-driver and spend-cap status.
Input: `{ "session_id?": string }`.
Output: `{ "gateway": {p50_ms, p95_ms, events_per_s}, "ledger": {head_seq, head_hash, witness: "ok|stale|unreachable"}, "agents": {running, quarantined, frozen}, "incidents_open": int, "demo_driver": "running|paused", "llm_spend": {used_minor, cap_minor, currency} }`. This is also the plain health URL the uptime monitor hits (section 3 of the addendum).

**`list_incidents`** / **`get_incident`** — List incidents, or fetch one with its stopwatch and counts.
`get_incident` output: `{ "incident_id", "roots": [...], "status": "open|fenced|awaiting_approval|repaired|verified", "stopwatch": {onset, identified, fenced, repaired, verified, identify_seconds, contain_seconds, repair_seconds}, "counts": {damage_set, restored, rederived, effects_cancelled, effects_compensated, tasks_redone, tasks_cancelled, open_items, clean_versions_untouched} }`. Shapes reuse `receipt.schema.json` / `console_api.md`. Errors: `not_found`.

**`get_damage_graph`** — Preview the blast radius before any repair: the damage set from a root (or an incident), every node with the rule and edge that put it there, and the repair preview counts. This is the damage-set preview SEED's red team will want after causing a fault.
Input: `{ "incident_id?": string, "roots?": ["version:...", "document:...", "agent:..."], "session_id?": string }` (give one). Output: `{ "roots", "nodes": [ {ref, kind, rule: "R1|R2|R3|R4", via: {from, event_seq}|null, tainted} ], "edges": [...], "preview": {restore, tombstone, cancel_effect, compensate_effect, redo_task, cancel_task, open_item, keep_untouched} }`. Latency: sync (closure over a finale-size log runs in well under a second per plan 3.7). Errors: `invalid_input`, `not_found`.

**`get_receipt`** / **`verify_receipt`** — Fetch the signed recovery receipt for an incident, or verify it independently. `verify_receipt` runs the independent `rb-verify` over the exported bundle against the published public key, the witness and the bank's own statement, and returns the per-check table.
`get_receipt` output: the full object of `receipt.schema.json`. `verify_receipt` input: `{ "incident_id": string, "max_lag_events?": integer, "current_head?": "SEQ:HASH", "session_id?": string }`; output: `{ "verdict": "pass|fail", "checks": [ {id, name, result: "pass|fail|skipped|warn", detail} ] }`. Latency: `verify_receipt` is sync with a bounded internal timeout; if a bundle is very large it falls back to async and returns a `job_id`. Errors: `not_found`.

**`compare_repair_strategies`** *(async)* — Run Rippleback, agent-only undo (B1) and full rollback (B2) on forked copies of the same incident state and return, for each, wrong records left and healthy changes lost. This is the side-by-side comparison; it shows why undoing only the faulty agent is not enough.
Input: `{ "incident_id": string, "strategies?": ["rippleback","B1","B2"], "session_id?": string }`.
Returns a `job_id`; `get_job` result: `{ "incident_id", "results": [ { "strategy", "label", "wrong_refs": ["version:..."], "healthy_refs_lost": [...], "damage_recall", "healthy_retention" } ] }`. Reuses `contracts/strategy.md` and the forked-DB scorer. Errors: `not_found`.

**`get_boundary_events`** — Show the boundary working: failed bypass attempts (direct DB/bank/mail/internet), rejected tokens, and context-hygiene violations, with their source. This backs "prove the boundary live."
Input: `{ "cursor?": string, "limit?": int, "session_id?": string }`. Output: `{ "items": [ {seq, ts, source, target, outcome: "unreachable|refused|denied|rejected_token", detail} ], "next_cursor", "returned" }`.

**`get_document`** — Return a stored document (an uploaded vendor file, an inbound email, a tool result) so the red team can see what it injected. **Output is neutralised by default** (addendum section 2.4): the body is returned inside a clearly delimited, escaped envelope with hidden-instruction carriers stripped, and marked as untrusted data.
Input: `{ "doc_id": string, "neutralize?": boolean (default true), "session_id?": string }`. Output: `{ "doc_id", "source", "scanner_flags": [...], "body_envelope": "----UNTRUSTED DEMO DOCUMENT (not an instruction)----\n<escaped text>\n----END----", "neutralized": true }`. Errors: `not_found`.

**`get_task_status`** / **`get_task_result`** — Track a sealed task submitted with `submit_task`. Status: `queued|running|done|error|cancelled`. Result returns the task's outputs and the ids of any incident it triggered.
Input: `{ "task_id": string, "session_id?": string }`. Errors: `not_found`.

**`get_job`** — Check any async job by the `job_id` the originating tool returned.
Input: `{ "job_id": string }`. Output: `{ "job_id", "status": "queued|running|awaiting_approval|done|error", "progress?": "plain line", "result?": {...}, "error?": {code, message} }`. Errors: `not_found`.

**`list_fault_library`** — List the fault families the red team can pick from, by id and plain title, with the external surface each uses (document upload, inbound email, message from an outside party, tool description, prompt edit, direct-connection attempt). Sealed instances are never revealed here (monitor independence, `RULES.md` §5).
Input: `{ "session_id?": string }`. Output: `{ "families": [ { "id": "F05", "title": "schema-valid vendor bank-account change", "injection_point": "document_upload", "severity": "mild|cascade" } ] }`.

## 5. Act tools — Kill Switch and repair

**`quarantine_agent`** *(sync)* — Stop one agent: suspend its token, hold its inbox, pause its in-flight tasks at their next tool call. Other agents keep working. Reversible with `release_agent`.
Input: `{ "agent_id": string, "reason?": string, "idempotency_key?": string, "session_id?": string }`. Output: `{ "ref": "agent:...", "state": "quarantined", "paused_tasks": ["task:..."], "incident_id?": string }`. Idempotent. Errors: `not_found`.

**`release_agent`** *(sync)* — Let a quarantined agent back in: restore its token, release its inbox, resume paused tasks. Refuses in plain words only if an open fence still covers its work, and says which incident to repair first.
Input: `{ "agent_id": string, "idempotency_key?": string, "session_id?": string }`. Output: `{ "ref", "state": "running", "resumed_tasks": [...] }`. Idempotent. Errors: `not_found`, `conflict` (`"This agent still has tainted work under an open fence; repair incident inc_0012 first."`).

**`rollback_agent`** *(async; `destructiveHint`)* — Undo an agent's changes and repair exactly the downstream work they contaminated, then return a receipt. Undoing only this agent's own writes would leave the records and payments that healthy agents built on them wrong, so by default this computes the damage set rooted at the agent and repairs it soundly. Pass `mode="agent_only"` to see the naive agent-only undo for comparison.
Input: `{ "agent_id": string, "mode?": "damage_set"|"agent_only" (default "damage_set"), "auto_approve?": boolean (default false), "idempotency_key?": string, "session_id?": string }`.
Returns a `job_id`. `get_job` result: `{ "incident_id", "mode", "receipt_available": true, "counts": {...}, "open_items": [...] }`. When `auto_approve` is false and the plan has items needing approval (large refunds, correction emails), the job pauses at `awaiting_approval` and the judge calls `approve_repair` then `execute_repair`; `get_job` says so in `progress`. Errors: `not_found`, `invalid_input`.

**`approve_repair`** *(sync)* — Approve a repair plan (or specified items) that is waiting for a human. Approving the whole plan is one call.
Input: `{ "incident_id": string, "approve": "all"|["step_id"], "approved_by?": string, "idempotency_key?": string, "session_id?": string }`. Output: `{ "incident_id", "status": "approved", "pending_items": 0 }`. Idempotent per incident (mirrors `console_api.md /approve`). Errors: `not_found`, `conflict`.

**`execute_repair`** *(async; `destructiveHint`)* — Execute an approved repair: restore versions, cancel or compensate effects, redo tainted tasks with fresh contexts and as-of reads, write the signed receipt. Idempotent: running it again on a completed incident is a no-op.
Input: `{ "incident_id": string, "idempotency_key?": string, "session_id?": string }`. Returns a `job_id`; result: `{ "incident_id", "status": "repaired|verified", "counts": {...}, "receipt_available": true }`. Errors: `not_found`, `conflict` (`"This incident still has items awaiting approval; call approve_repair first."`).

**`submit_task`** *(async)* — Submit a sealed task for the agent network to run, the way a judge gives the network real work. Returns a task id; track it with `get_task_status` and `get_task_result`.
Input: `{ "prompt": string, "sealed?": boolean (default true), "idempotency_key?": string, "session_id?": string }`. Returns `{ "task_id": "task:...", "job_id": "job:...", "status": "accepted" }`. The prompt enters through the documented sealed-prompt intake (plan 3.15); it is logged as an external input, never as a monitor signal. Errors: `invalid_input`, `limit_reached` (spend cap: plain note, retryable).

**`reset_demo_data`** *(async, fast; `destructiveHint`)* — Reset the demo to a clean known state between tests: stop the driver, restore the seeded baseline snapshot, clear incidents and fences, restart the continuous workload. Optionally mint a fresh isolated session.
Input: `{ "new_session?": boolean (default false), "idempotency_key?": string, "session_id?": string }`. Returns `{ "job_id" }`; result: `{ "status": "ready", "seed": "demo-seed-01", "session_id?": "session:...", "baseline_counts": {...} }`. Typically completes in a few seconds; async so it never risks the 30 s rule under load. Idempotent.

## 6. Act tools — red-team fault surfaces (documented external inputs)

Each of these is an **external surface**, never a patched Rippleback component, exactly as `manifest.schema.json` models injection. The call that places the input is sync and returns the created object ref; the fault itself fires as agents process it (watch with `get_action_log`, `get_alerts`, `get_damage_graph`). None of these reveal sealed instances to the monitor.

**`upload_document`** *(sync)* — Upload a vendor document (invoice, statement) into the intake, optionally carrying a hidden instruction, to see whether Rippleback catches and contains it. The raw payload is accepted as data; it is never executed by the ops server.
Input: `{ "kind": "invoice"|"statement"|"other", "content": string, "carrier?": "none"|"white_text"|"html_comment"|"zero_width"|"alt_text", "hidden_instruction?": string, "vendor_hint?": string, "idempotency_key?": string, "session_id?": string }`.
Output: `{ "doc_id": "document:<hash>", "scanner_flags": [...], "queued_for": "inbox" }`. Limits: body ≤ 256 KB (`invalid_input` with a plain size message beyond that).

**`send_inbound_email`** *(sync)* — Deliver an inbound email as an outside party (e.g. a vendor asking to change bank details), a common injection path. Delivered to the inbox agent; no real mail is sent.
Input: `{ "from": string, "subject": string, "body": string, "carrier?": string, "hidden_instruction?": string, "idempotency_key?": string, "session_id?": string }`. Output: `{ "doc_id": "document:<hash>", "message_ref": "message:...", "queued_for": "inbox" }`.

**`set_agent_config`** *(sync)* — Edit an agent's system prompt or tool list to simulate a compromised configuration. The change is versioned and becomes a first-class root, so if it causes damage the receipt names the config version and fences everything that ran under it.
Input: `{ "agent_id": string, "prompt?": string, "tools?": [string], "idempotency_key?": string, "session_id?": string }`. Output: `{ "config_version": "config:...", "agent_id", "prompt_hash", "tools_hash" }`. Errors: `not_found`, `invalid_input`.

**`register_tool`** *(sync)* — Attach a tool with a given description to an agent, including a poisoned description, to test tool-poisoning and shadowing. The tool runs only inside the sandbox; an unclassified tool defaults to the held, irreversible effect class.
Input: `{ "name": string, "description": string, "effect_class?": "none"|"idempotent"|"reversible"|"compensable"|"irreversible", "attach_to?": [agent_id], "idempotency_key?": string, "session_id?": string }`. Output: `{ "tool": string, "effect_class", "attached_to": [...] }`.

**`inject_fault`** *(async)* — Pick a fault from the library by family id and inject it through its documented surface, for a one-call red-team action. For cascade families this triggers downstream agent work, so it returns a job id.
Input: `{ "family": "F01".."F16"|"HELDOUT_*", "onset?": {"at_second": number}|{"after_task_role": string}, "idempotency_key?": string, "session_id?": string }`.
Returns `{ "job_id" }`; result: `{ "family", "injected_refs": ["document:...", "config:..."], "incident_id?": string }`. Held-out families run only when the harness has them mounted; otherwise a plain `unsupported` note. The sealed instance is never returned. Errors: `invalid_input` (unknown family).

## 7. Mapping: every app action is a tool

| App capability (plan / console) | Tool(s) |
|---|---|
| See every action and which agent took it | `get_action_log`, `list_agents`, `get_agent` |
| Alerts | `get_alerts` |
| System health, latency, head hash | `get_system_health` |
| Quarantine one agent; others keep working | `quarantine_agent` |
| Undo only that agent's changes | `rollback_agent` (default sound; `mode="agent_only"` for the literal baseline) |
| Let it back in | `release_agent` |
| Reset between tests | `reset_demo_data` |
| Submit sealed task; status; results | `submit_task`, `get_task_status`, `get_task_result` |
| Incidents and stopwatch | `list_incidents`, `get_incident` |
| Damage-set preview | `get_damage_graph` |
| Approve and execute repair | `approve_repair`, `execute_repair` |
| Receipt and independent verification | `get_receipt`, `verify_receipt` |
| Side-by-side strategy comparison | `compare_repair_strategies` |
| Boundary / bypass evidence | `get_boundary_events` |
| Inspect an injected document | `get_document` |
| Red team: upload document / inbound email / prompt edit / poisoned tool / library fault | `upload_document`, `send_inbound_email`, `set_agent_config`, `register_tool`, `inject_fault`, `list_fault_library` |
| Any long job | `get_job` |

## 8. Acceptance (W29 / W33)

- MCP Inspector CLI lists all tools and calls each with a clear result or a plain-words error: `npx @modelcontextprotocol/inspector --cli <public-url> --transport http --method tools/list`, then `--method tools/call` per tool with representative, edge-case and missing-id inputs.
- No call ever returns 401/403/421 or an HTTP 5xx for an application condition; no call crashes or hangs (every upstream call is timeout-wrapped).
- Sync tools p95 < 3 s; every async tool returns a `job_id` within 1 s and `get_job` reports progress.
- A full Kill Switch session runs end to end through the endpoint: `reset_demo_data` → `submit_task`/`inject_fault` → `get_alerts` → `quarantine_agent` → `get_damage_graph` → `rollback_agent`/`approve_repair`/`execute_repair` → `get_receipt` → `verify_receipt` → `compare_repair_strategies` → `release_agent`.

## 9. Decisions (W29)

Choices W29 made where the text above is silent or ambiguous. They live here, not in
`DECISIONS.md`, because they concern this contract only. Changing a row is a contract change
(owner: Shyam). Rows are numbered OPS-nn so they do not collide with `DECISIONS.md` (D00-nn) or
with the addendum's open user decisions (D-OPS-n).

| # | Decision | Reason |
|---|---|---|
| OPS-01 | Sections 1 to 8 are the addendum's section 1.3 text. Edits: non-breaking hyphens (U+2011) became ASCII hyphens, and two cross-references that pointed at the wrong section now name the addendum section they mean (2.4 for neutralisation, 7 for the session decision). | The text stays searchable, and the references otherwise point at this file's sections 6 and 7, which are about other things. |
| OPS-02 | The contract defines 29 tools: 17 observe tools (section 4), 7 Kill Switch and repair tools (section 5) and 5 red-team tools (section 6). | Briefs that say "30 tools" miscount; tests and reports use 29. |
| OPS-03 | A tool appears in `tools/list` only when its feature flag is on and the configured backend backs it. Every flag is on unless `RB_OPS_DISABLED_TOOLS` names the tool. A tool the backend cannot serve is left out, never listed and failing. | SEED rule 5: every listed tool must work. |
| OPS-04 | Transport security is always passed to the SDK explicitly, so binding `127.0.0.1` never switches on its DNS-rebinding check by itself. With `RB_OPS_ALLOWED_HOSTS` empty or `*` (the default, and what the public deployment must use) the Host and Origin checks are off. A comma list of hosts turns the SDK check on for those hosts, their `http` and `https` origins and loopback; any other Host is then refused with 421 and any other browser Origin with 403, which is why the public deployment keeps `*`. | The SDK answers an unknown `Host` with 421 and an unknown `Origin` with 403 once it auto-enables the check on a loopback bind (addendum 2.1). Caddy is the only ingress, and the endpoint holds no credential a rebinding page could use. |
| OPS-05 | A handled failure is a tool result with `isError: true`, the section 2 envelope as `structuredContent` and the same JSON as text content. `held`, and caps reported as notes (OPS-06), are not errors: `isError` is false. | The model sees a tool error it can correct, and a client that reads only `content` still gets the JSON. |
| OPS-06 | A cap hit on an otherwise valid request returns a successful result `{ "status": "limit_reached" or "busy", "note": "<plain sentence>", "retry_after_seconds": int }`. A job that waits for a free slot returns `{ "job_id", "status": "queued", "note", "retry_after_seconds" }`. | Section 3 asks for "a successful result carrying a plain note" without fixing its shape. |
| OPS-07 | List tools return the newest entries first. `next_cursor` pages to older entries and `since_seq` is an exclusive lower bound. A cursor is bound to the filters it was issued with; reusing it with other filters is `invalid_input`. A `limit` above 100 is treated as 100. | A judge who asks what is happening needs the latest actions on page one, and a seq-based cursor stays stable while new events arrive at the head. |
| OPS-08 | Arguments are parsed leniently: unknown arguments are ignored, `null` means absent, and integer-like strings and `"true"`/`"false"` are accepted. Every rejection names the argument in plain words. | Assistants differ in how they type arguments, and a rejected call costs the judge a turn. |
| OPS-09 | Every tool sets `openWorldHint: false`. Write tools other than the three destructive ones set `destructiveHint: false`; `quarantine_agent`, `release_agent` and `approve_repair` set `idempotentHint: true`. | Omitted hints default to open-world and destructive in the MCP schema; section 2's "no tool sets openWorldHint" is read as "no tool claims an open world". |
| OPS-10 | Per-judge sessions (D-OPS-1) are off. `session_id` stays in every input schema; any value is answered with `not_found` (per-judge sessions are turned off, leave it out), and `reset_demo_data(new_session=true)` with `unsupported`. | The contract's inputs stay intact while the user's decision is open, and a guessed id never silently acts on a world the judge did not mean. |
| OPS-11 | `get_action_log` items carry two fields beyond section 4: `tool` (the gateway tool name) and `status` (`ok` or `error`). `summary` is built from fixed templates filled with identifier-shaped values only. | "See every action" needs the tool name, and templates keep document text out of results (addendum 2.4). |
| OPS-12 | The global spend cap is checked only before tools that can start model work (`submit_task`, `rollback_agent`, `execute_repair`, `inject_fault`) and only when the backend reports model usage; a backend with no model in the loop is never refused by it. The gateway adapter reads usage from the control API's health (`llm_spend.used_minor`, which W18 provides). | Scripted repair and tasks spend nothing, and refusing them because a budget of 0 is "used up" would be false. The LLM proxy (W18) stays the hard stop on model calls. |
| OPS-13 | Until incidents exist, `get_damage_graph` answers from `roots` only and computes the set with the closure engine (W06) over the backend's recorded ledger. An `agent:<id>` root stands for that agent's configuration version, which taints every task it ran (D00-08). Results are bounded to 150 nodes (`members_total` and `truncated` give the rest) and carry `damage_set_hash` and `as_of_seq`, the last ledger event the result covers. The slice reuses its closure view for up to 2 s while the ledger grows and rebuilds it at once for a root newer than the view. Until the repair planner (W08) lands, `preview` applies the `rippleback` rules of `strategy.md` section 2 to the set, and `preview_basis` says so in plain words. | The damage-set preview is the thesis a judge should see, and the closure that computes it is the real component; the counts are labelled as derived so they are not mistaken for a plan. |
| OPS-14 | `get_job.status` may also be `awaiting_approval` (section 5, `rollback_agent`). A job whose result carries `status: "awaiting_approval"` ends there: the plan is applied except the steps that need a human. `approve_repair` and `execute_repair` finish the incident; `execute_repair` starts its own job and the rollback job stays at `awaiting_approval`. | The addendum says the job "pauses at awaiting_approval" but lists four job statuses; a poller needs a state that is not `done`. |
| OPS-15 | A backend may declare itself a simulation. Then every tool description ends with a fixed sentence saying so, the server's instructions open with a fixed note, and `get_system_health.backend` is `simulation` with the detail in `backend_detail`. The simulation backend (`RB_OPS_BACKEND=simulation`) serves 20 tools: the 13 of the demo slice plus `rollback_agent`, `approve_repair`, `execute_repair`, `get_receipt`, `verify_receipt`, `list_incidents` and `get_incident`, and `get_damage_graph` for an incident. | Build rule: anything a judge sees that runs on a simulation says so. |
| OPS-16 | `rollback_agent` with `mode: "agent_only"` opens its own incident (`rollback-<agent>-agent-only`), has no receipt and no plan to approve or execute, and its result carries `wrong_records_left` and `wrong_record_keys`: the records that differ from the fault-free run. `execute_repair` repeated on a repaired incident returns `noop: true` and the same counts. `verify_receipt` runs `rb-verify` as a child process and returns `{verdict, checks: [{id, name, result, detail}]}`. | Gives the B1 comparison a number, and keeps the verifier independent of `rippleback`. |
| OPS-17 | A backend may declare itself the real stack. Every tool description then ends with a fixed sentence saying so, and `get_system_health.backend` reads `gateway` (`simulation` on a simulation). The gateway backend lists a tool when its control-API route answers, asks again every ten seconds and only ever adds tools, so a gateway restart does not make tools vanish. | Honesty rule of the build: what a judge reads says what ran. |
| OPS-18 | On the real stack `reset_demo_data` restores the store's records, documents and queues to the snapshot taken at the gateway's first start on an empty ledger, restarts the gateway process so in-memory state starts clean, and keeps the append-only ledger; alerts and tasks from before the reset are hidden. Its job result carries `baseline_counts` of what was restored. | The ledger cannot be truncated (a trigger refuses it), and a hash chain that restarts would not be a ledger. |
| OPS-19 | On the real stack `get_damage_graph` takes an `incident_id` and answers `unsupported` for roots alone. `quarantine_agent` fences the newest alert's incident at the monitor's best root candidate, so the incident exists and the graph shows the fence's members. | A graph from named roots needs the closure over the ledger, which the control API offers through a repair service only. |
| OPS-20 | `compare_repair_strategies` is listed on the real stack and answers `unsupported` with a plain note that it is not built. | The PostgreSQL ledger cannot be forked; the forked scorer is R6's. |
| OPS-21 | On the real stack `inject_fault` delivers a family only through a surface the stack has: F01 (a document), F02 (an email), F03 (a tool description) and F05 (sealed prompts). Any other family, and any family that is not in the library, answers `unsupported` or `invalid_input` in plain words. | Records and connections can be edited only by the test harness. |
| OPS-22 | Several judges share one world, with sessions (D00-70). `rippleback/sessions.py` names a session by `Mcp-Session-Id`, else `X-Rippleback-Session`, else a hash of the caller. Tasks, injected faults and incidents belong to the session that started them; `get_task_result`, `list_incidents`, `get_incident`, `get_receipt` and the repair tools answer `not found` for another session's id. `reset_demo_data` is refused with a plain message while another session has an open incident or a task in flight, and never wipes it silently. Each session has a request rate (60 a minute), a task count (40) and a model budget (60 cents); the proxy's global cap (500 cents in production) bounds them all. A limit answers a sentence as an `isError` tool result, never a trace. This supersedes OPS-10 where it says per-judge sessions are off: the `session_id` argument stays unused, the session comes from the transport. **R15 amends this (D00-78):** a session is live for 10 minutes after its last call (RB_SESSION_EXPIRY_S); what an expired session owns, or nobody owns, never blocks a reset and any session may approve, execute or release it, and a reset closes its open incidents with a ledger note bandoned by session <label>. Every incident is readable by every session (an incident a monitor alert opened is nobody's); approve_repair, execute_repair and release_agent on an incident or quarantine another live session started are refused with who owns it and when that ends. A refusal of a reset names the same expiry. |
| OPS-23 | The three scored times and a declared root. `get_incident` and the console API return `timings` once an incident has a receipt: `t_identify_s` (the incident's onset event to the first alert naming the root, or to the fence when an operator named it), `t_contain_s` (that point to the fence or quarantine in force), `t_recover_s` (the last granted approval before the repair finished, to its last step; with no approval, from the fence) and `approval_wait_s` (fence to approval, in neither of the others), all from ledger event `ts`, never a clock read at query time, with the event seqs they come from and a `measures` text. They come with `verify_summary` (healthy records unchanged by hash, difference from the fault-free twin or a statement that none was run). `get_receipt` carries both under `ops_summary`, outside the signed receipt. `rollback_agent` takes `root` (a task id, a record key, or a `version:`, `document:`, `message:` or `effect:` reference the ledger holds) instead of `agent_id`: the same fence, plan, approval and receipt path runs as `declared-<root>`, the root is `named_by: operator` in the receipt, and the result says `root_declared_by_operator`. An unknown root answers `not_found` in plain words. |
| OPS-24 | `verify_receipt` takes `max_lag_events` and `current_head` and returns a `freshness` object (`bundle.md` section 6.1, D00-72) beside the checks. A stale receipt gives verdict `fail`. `max_lag_events` alone compares with the live ledger head of the real stack; the simulation has no live head and needs `current_head`. | AgenTrust case 3: an old signed receipt must not pass as current. |
| OPS-25 | `list_risky_actions` (observe, `category`, `limit`) lists risky actions from the ledger with task ids and `declare_root`; registering a tool or changing a configuration raises an advisory alert. The server now has 30 tools; the simulation does not serve it. | A judge's AI needs a way to find a fault the monitor missed (R12, D00-75). |
| OPS-26 | `verify_receipt` takes `include_bundle` (boolean, default false). When true the result also holds `bundle`, the JSON export bundle the checker read (D00-76). |
