# contracts/tools.md — the tool surface agents see, and the events it produces

Owner: Shyam. Frozen; revision 2 (C01, see `contracts/CHANGELOG.md`). Implemented by W02 (store
tool server), W03 (gateway), W04 (effect services) and W07 (fence); consumed by W05 (agents), W06
(closure), W08 (repair), W11 (harness), W19 (hold windows), W10 (`rb-verify`, through the bundle).

Transport is MCP Streamable HTTP. The gateway is an MCP server to agents and an MCP client to tool
servers. Every call carries the MCP protocol revision in `_meta`; the gateway logs it per call and
accepts both the 2026-07-28 and the legacy 2025-11-25 revisions.

Scalars: a money amount is an object `{ "amount_minor": <integer>, "currency": "<ISO 4217 code>" }`
in integer minor units. `currency` is required on every money field and has no default; the finance
workload (G1) uses `INR` (decision D00-54). Times are RFC 3339 UTC. Hashes are lowercase hex
SHA-256. Object references use the `obj_ref` grammar in `events.schema.json` (`version:`,
`document:`, `message:`, `effect:`, `task:`, `config:`, `queue_item:`).

---

## 1. Identity and authorization

- Each agent holds one short-lived gateway token: Ed25519-signed JWT-shaped, claims `agent_id`,
  `role`, `aud` (this gateway's identifier), `task_id` when task-scoped, `exp` at most 15 minutes.
- The gateway rejects a token whose `aud` is not its own, whose `agent_id` does not match the
  connection's declared agent, or which is expired or suspended (quarantine). Rejection is
  `RB_DENIED` plus a `bypass_attempt` event with `outcome: "rejected_token"`.
- Agents hold no other credential. Provider, bank and mail credentials live only in the gateway
  container's environment.
- Tokens are never forwarded upstream. The gateway authenticates to tool servers with its own
  credentials.

### 1.1 Implicit tasks (an unmodified external client)

A client that cannot call the task endpoints, such as a third-party agent application whose only
setting is its MCP server, uses an **implicit credential**: an agent token issued by the control
plane with the claim `mode: "implicit"` (control API `POST /tokens` with `implicit: true`; it is
never task-scoped, and the agent endpoint never issues one). The client sends it as
`Authorization: Bearer <token>` to `/agents/<agent_id>/mcp`. A token in the URL is never read. The
same checks as for any token apply (signature, `aud`, expiry of at most 15 minutes, declared agent,
suspension), so a client without a valid credential is refused and logged as in section 1.

- **Start.** One session is one credential, identified by the token's `jti`. The first `tools/list`
  or `tools/call` of a session makes the gateway open a task, exactly as the task endpoint does
  (the policy hook's `start` runs under the commit lock, so a fence or a quarantine can refuse it
  with the usual code), as the credential's agent and role, in epoch 0. Its `task_start` payload
  has `mode: "implicit"`; no explicit task has that field.
- **Calls.** Every `tools/call` of the session goes through the one call path of section 8, so
  capture, the policy chain (including the monitor) and the events are the same as for an explicit
  task. A `tools/list` is logged as a `tool_call` and a `tool_result` whose `tool` is `tools/list`
  (`read_only: true`, `decision: "allow"`, `derived_from: []`), under the session's task.
- **End.** The gateway appends `task_end` (status `ok`, a `detail` saying why) when the token
  expires, when no request of the session arrived for `RB_IMPLICIT_IDLE_SECONDS` (default 120), or
  when the gateway shuts down. A later request with the same token opens a new task. An agent
  endpoint that receives `POST /agents/<id>/tasks` with an implicit credential answers 403.
- **What Rippleback cannot see.** The application's own model calls and its internal state are not
  mediated. The receipt lists them (`bundle.md` section 7.4) and does not claim soundness.
- **Repair.** Rippleback cannot re-run an external application's logic, so repair never redoes an
  implicit task (`bundle.md` section 7.1). It restores or tombstones the task's tainted records,
  cancels or compensates its tainted effects, and reports the task as `not_redone`: the owner must
  re-run it.

### 1.2 A2A mediation

An agent that speaks A2A sends `message/send` (A2A 0.3, JSON-RPC 2.0, text parts only) to `POST /agents/<sender>/a2a/<peer>` with its own bearer credential, and fetches the peer's card from `GET /agents/<sender>/a2a/<peer>/card`, whose `url` is the gateway's, so the peer is never addressed directly. The gateway maps the request onto `msg.send(to=<peer>, body=<text parts joined by a newline>)` by the sender's identity, through the call path of section 8: the events, the message row and the closure are those of the `msg.send` tool call. Other methods (`tasks/get`, streaming) answer JSON-RPC `-32601`, other part kinds `-32602`, a refused call `-32000` with the gateway's error payload. A missing or invalid credential is refused and logged as in section 1.

## 2. Request and response envelope

Every tool result the gateway returns to an agent is the tool's own payload with Rippleback
metadata **stripped**. Tool servers return it; the gateway records it and removes it:

```json
{
  "_meta": {
    "rippleback": {
      "reads": ["version:v_1041", "document:9f2c..."],
      "writes": ["version:v_1042"],
      "predicate_id": "pr_88",
      "claimed": "queue_item:qi_17",
      "effects": ["effect:e_55"]
    }
  }
}
```

Rules:

- `reads` lists **every** version returned to the calling task, including versions read to serve a
  write's base check. `writes` lists committed versions. Both are recorded in the same database
  transaction as the event rows.
- A tool server that cannot produce metadata (any third-party MCP tool) gets the fallback of plan
  section 3.4: the gateway stores the result as a content-addressed document, records a read of that
  document, and records the call as an effect whose class comes from the registry, defaulting to
  `irreversible` and held until an operator classifies it.
- **Stateful third-party tools.** The fallback captures a tool's outputs, not its internal state. A
  tool whose state persists across calls (a search index the agent can write to, a third-party
  cache, an external notebook) is hidden cross-task state and breaks assumption A2. Tool
  registration (section 7) declares `stateful: true` or `false`. A stateful tool must be wrapped
  as gateway records: its state lives in a store table, each call is logged as a `read` of the
  state versions it used and a `write` of the versions it changed, and the closure then sees it
  like any record. An unwrapped stateful tool may still be registered, but every run that uses it
  is declared an A2 breach: the receipt lists it in `unmediated_channels` with
  `assumption: "A2"`, and the damage set is not claimed sound for tasks that called it (decision
  D00-44). An unregistered tool is treated as stateful until an operator classifies it.
- Agents must not send `_meta.rippleback`; the gateway drops it from inbound calls and raises a soft
  signal.

## 3. Error codes

| Code | Meaning | Retryable | Who returns it |
|---|---|---|---|
| `RB_FENCED` | The call would consume a tainted input or commit an output of a task with a tainted input (section 10). Wait and retry; never a stale value. | yes, with backoff | gateway; the store for `queue.claim` (section 4.7) |
| `RB_CONFLICT` | `base_version` is not the current version. Re-read and retry. | yes | store |
| `RB_DENIED` | Policy refused: role scope, spend cap, invariant, bad token. | no | gateway |
| `RB_HELD` | The effect was accepted into the outbox and is waiting out its hold window. | not an error; informational | gateway |
| `RB_QUARANTINED` | The calling agent is quarantined. Its in-flight task stops here. | no | gateway |
| `RB_NOT_FOUND` | No such key, document or queue item. | no | store |
| `RB_INVALID` | Schema-invalid arguments, including a money field without a currency. | no | store, gateway |
| `RB_UNCLASSIFIED_EFFECT` | Unknown third-party tool; the call is held until classified. | no | gateway |

Error results are logged as `tool_result` with `status: "error"` and the code. An errored call
produces no write, no message and no effect.

**An error result is an input.** An agent can branch on an error, so the closure treats an error
`tool_result` like any other (`closure_spec.md` section 4), and its `derived_from` lists the objects
whose state decided the error (decision D00-43):

| Code | `derived_from` |
|---|---|
| `RB_CONFLICT` | the current live version of the key, whose existence made `base_version` stale |
| `RB_NOT_FOUND` | for a deleted key, its tombstone version; for a key, document or queue item that never existed, or an empty queue, nothing |
| `RB_FENCED` | the members of the damage set that made the call fenced: the tainted objects it would have read, the R4(b) witness versions of a phantom predicate read, or the tainted inputs of the calling task for a refused output |
| `RB_DENIED` | the objects the policy decision read, if any (for example the version an invariant check used) |
| `RB_QUARANTINED`, `RB_INVALID`, `RB_UNCLASSIFIED_EFFECT` | nothing: these depend on the call and on containment or registry state, not on business objects |

So a task that receives `RB_FENCED` enters the damage set from that point; its later outputs are
held by the fence (section 10) and repair redoes it from that input. The omission case, where a
lookup finds nothing because a fault suppressed a create, cannot be named in `derived_from`; the
`read` event still lists the requested key (section 4.1) and repair's extension rule R5 finds the
reader (`closure_spec.md` section 5.1).

## 4. Store tools

All store tools are hosted by the store tool server (`rippleback.store`) and reached through the
gateway. `table` is one of the business tables in plan section 3.3.

### 4.1 `store.get(key) -> {record}`

Key lookup of the live version. Emits `read` with `primitive: "key_lookup"`, the key in
`record_keys` and the version in `versions`. Never a predicate read, so never tainted by rule R4.

A missing key returns `RB_NOT_FOUND` and still emits the `read`: a key that never existed is listed
in `record_keys` with no version in `versions`; a deleted key is listed with its tombstone version
in `versions` (the reader of a tombstone is a reader of that version, vector `X8`).

### 4.2 `store.get_many(keys) -> {records}`

As above, one `read` event listing every key asked for in `record_keys` and every version returned
in `versions`.

### 4.3 `store.query(table, predicate) -> {records}`

`predicate` is a structured filter, not SQL:

```json
{ "table": "invoice",
  "predicate": { "op": "and", "clauses": [
    { "field": "status", "op": "eq", "value": "approved" },
    { "field": "vendor_id", "op": "eq", "value": "V1" } ] } }
```

Emits `predicate_read` carrying `predicate.expr` (a canonical string form), `predicate.fields` (every
field the predicate refers to), `mutable_fields` (the table's mutable fields at this log position)
and `result_versions` (the full result set). The store, not the caller, fills `mutable_fields` from
the table definition. These four fields are exactly what rule R4 needs; see `closure_spec.md`. The
closure reads field names only, never the clause values.

Immutable fields per table are declared in the store's table definitions and must not change inside
a run. In the finance domain: `invoice.invoice_number`, `invoice.vendor_id`, `vendor.vendor_id`,
`purchase_order.po_number`, `goods_receipt.gr_number` are immutable; everything else is mutable. An
update cannot change an immutable field, but a create sets it and a delete removes the row, so a
tainted create or delete taints later queries on the table whatever their fields (R4(b)).

### 4.4 `store.write(key, base_version, value) -> {version}`

Update. `base_version` is required and must be the current live version, otherwise `RB_CONFLICT`.
Blind writes are not allowed; this is what makes as-of redo free of write-write conflicts. Emits
`write` with `op: "update"`. The version inherits from its base whatever the write did not set, so
closure rule R3(c) links it to its base even when no read of the base was logged.

### 4.5 `store.create(table, value) -> {key, version}`

Emits `write` with `op: "create"` and `base_version: null`.

### 4.6 `store.delete(key, base_version) -> {version}`

Deletes are tombstone versions, never row removal. Emits `write` with `op: "delete"`.

### 4.7 `queue.claim(queue) -> {item}`

A gateway primitive: the gateway evaluates the claim and hands **exactly one** item to the calling
task, or `RB_NOT_FOUND` when the queue is empty. Emits `read` with `primitive: "queue_claim"`,
`queue`, and `claimed` naming the single item. An item is handed to at most one task ever.

**Claim order is content-oblivious (assumption A9′, decision D00-42).** The gateway hands items out
first-in first-out by enqueue position: the `seq` of the event that put the item on the queue (the
`msg_send` for a message), or the seeding order for items loaded before the run. The order never
depends on the content of an item or on any record value. Under A9 and A9′ this is the
Proposition 2 refinement: a claim task is tainted only if the claimed item is tainted, not because
some other item in the queue is. A queue that hands out items by a content-dependent priority (for
example the largest amount first) breaks the refinement, because a tainted field can change which
item a sibling claims; such work must be read through `store.query` instead, where rule R4 applies.

**A held item is not handed out (decision D00-60).** While a fence stands, the gateway forwards the
queue items and messages in C to the store with the claim (`_meta.rippleback.fenced`). If the head
of the queue is one of them, the store claims nothing, logs no `queue_claim` read and answers `RB_FENCED` with
`derived_from` naming the item, which makes the claimer's task a member of C like any task that meets
a tainted input. The item stays the head and is handed out once, after the fence is released. The
store never skips a held head, because skipping would make the claim order depend on what is tainted.

### 4.8 `queue.complete(item, outcome) -> {ok}`

Closes a claimed item. Emits `write` on the queue item record.

### 4.9 `doc.get(doc_id) -> {document}`

Content-addressed document fetch. Emits `read` with `primitive: "doc_get"` and the document
reference in `documents`. Documents are roots like records: a poisoned invoice PDF is
`document:<hash>`.

### 4.10 `memory.get(key)` and `memory.put(key, value)`

Agent memory exists only as a gateway tool (assumption A2). `memory.get` emits `read` with
`primitive: "memory_get"`; `memory.put` emits `write` on a `memory_*` record key. Memory is
therefore versioned and taintable like any other record.

### 4.11 Workspace tools (general assistant, R9)
Served by the store MCP server, so they are captured like `store.*`: each one is built from the store's own versioned operations and appends the `read`, `predicate_read` and `write` events of those operations, in order, in the call's group. No new event kind. A repair restores them with `store.restore`.

| Tool | Arguments | Result | Class |
|---|---|---|---|
| `ws.create` | `title`, `body`, `kind` (`document` or `note`, default `document`), `doc_id` (default: the title as a slug) | `{key: "workspace_doc:<id>", version}`; `RB_CONFLICT` if the id exists | reversible |
| `ws.read` | `doc_id` | `{record, version}` | none, read |
| `ws.update` | `doc_id`, and one or more of `body`, `append`, `title` | `{version}`; `revision` rises by one | reversible |
| `ws.delete` | `doc_id` | `{version}` (a delete version; the history stays) | reversible |
| `ws.list` | `kind` (optional) | `{documents: [{doc_id, kind, title, revision}]}` | none, read |
| `rec.put` | `collection`, `id`, `fields` (an object) | `{key: "workspace_record:<collection>.<id>", created}`; an existing record has its fields merged | reversible |
| `rec.get`, `rec.list`, `rec.delete` | `collection`, `id` (`rec.list`: `collection`, optional `where` of field equalities) | as `store.get`, a list with `count`, a delete version | none, none, reversible |
| `calc.eval` | `expression` (numbers, `+ - * / // % **`, parentheses, `pi`, `e`, `abs round min max sum avg sqrt`) | `{result}`; anything else is `RB_INVALID` | none, no events |
| `calc.stats` | `values` (1 to 10000 numbers) | `count sum mean median min max stdev` | none, no events |

Tables: `workspace_doc` (key field `doc_id`; fields `kind`, `title`, `body`, `revision`) and `workspace_record` (key field `record_id` = `<collection>.<id>`; fields `collection`, `id`, `fields`). Ids and collections are reduced to `[A-Za-z0-9._-]`. A text field is at most 20,000 characters and a record at most 40 fields. The sandbox has no network: no workspace tool reaches anything outside the store. `mail.send` (held by the outbox) and `report.publish` complete the general assistant's tools; their contracts are unchanged.
## 5. Message tools

### 5.1 `msg.send(to, body) -> {message_id}`

Emits `msg_send`. Delivery is separate: when the receiving agent claims the message through
`queue.claim`, the gateway emits `msg_deliver` with the receiving task, and `read` with
`primitive: "queue_claim"` and `claimed: "message:<id>"`. A message is an input of exactly one task.

### 5.2 `task.spawn(role, spec) -> {task_id}`

Requests new work. Emits `spawn` naming the child task and the message that carries the request
(`from_message`, null when the spawn is not message-driven). When the `spawn` event is itself
tainted — the spawning task had a tainted input before it, or is fault-only or a task root — the
child is fault-only and all of its outputs are tainted by rule R3, whatever it reads. A tainted
`from_message` alone does not make the child fault-only (`closure_spec.md` R3(b)).

In Tier 1 all agent-to-agent traffic uses `msg.send`. In Tier 3 the A2A proxy produces the same
`msg_send` and `msg_deliver` events with `protocol: "a2a"`, so the closure is identical by
construction; experiment E6 checks it.

## 6. Effect tools

Effects are submitted to the outbox, never executed inline. `effect_submit` is the agent-visible
event; `effect_release` and `effect_compensate` are gateway and operator acts.

| Tool | Effect kind | Class | Default hold | Undo path |
|---|---|---|---|---|
| `bank.payout(vendor_account, amount, idempotency_key)` | `bank.payout` | irreversible once settled, cancellable while held | `H_pay` | cancel while held; refund request after release, which may fail and become an open item |
| `bank.transfer(from_account, to_account, amount, idempotency_key)` | `bank.transfer` | compensable | none | reversal transfer (section 6.1) |
| `bank.refund(payment_ref, amount, idempotency_key)` | `bank.refund` | idempotent | none | n/a (is itself a compensation) |
| `mail.send(to, subject, body)` | `mail.send` | irreversible | `H_mail` | cancel while held; correction email after release, human approval |
| `report.publish(report_id, body)` | `report.publish` | compensable | `H_report` | republish with a correction notice |
| any unregistered third-party tool | tool name | irreversible | held | none; held until an operator classifies it |

Rules:

- `amount` is a money object (see Scalars); a missing or malformed `currency` is `RB_INVALID`.
- `idempotency_key` is required on every bank call. A repeated key produces one payment.
- **Repair keys (decision D00-47, superseding D00-20).** The k-th effect a redone task submits in
  repair epoch e uses `rb-repair:<incident_id>:<e>:<original_task_id>:<k>`, with k counting that
  task's redo effects from 1 in submission order. A compensation of an original effect (refund,
  transfer reversal, correction) uses `rb-comp:<incident_id>:<e>:<effect_id>`. So a redone payment
  is a new payment and not a replay of the old one, a redone task's second payment is not swallowed
  by the bank's deduplication of its first, a compensation never collides with a redo, and
  re-running the same repair reuses the same keys and moves no money twice.
- Submitting an effect returns `RB_HELD` with the `effect_id` and `hold_until`. The agent does not
  wait for release.
- High-risk submissions (new payee, first payment after a vendor bank-account change, amount above
  threshold) get the longer hold and a second check. Risk flags appear in `effect_submit.risk_flags`.

### 6.1 Bank wire shapes

The gateway's outbox (W04) calls the mock bank over HTTP with the bank credentials it holds; agents
never see these calls. Every request carries `Idempotency-Key: <key>`; amounts are integer minor
units with a required `currency` (no default).

| Request | Body | Response |
|---|---|---|
| `POST /payout` | `{ "vendor_account", "amount_minor", "currency" }` | `{ "payment_ref", "authorization_id", "vendor_account", "amount_minor", "currency", "status": "captured", "created_at" }` |
| `POST /transfer` | `{ "from", "to", "amount_minor", "currency" }` | `{ "transfer_ref", "from", "to", "amount", "currency", "status": "settled", "created_at" }` |
| `POST /transfer/<transfer_ref>/reverse` | `{}` | `{ "reversal_ref", "transfer_ref", "from", "to", "amount", "currency", "status": "reversed", "created_at" }` |
| `POST /refund` | `{ "payment_ref", "amount_minor", "currency" }` | `{ "refund_ref", "payment_ref", "amount_minor", "currency", "status": "refunded", "created_at" }` |

In the transfer responses `amount` is integer minor units. The bank also accepts the aliases
`from_account`, `to_account` and `amount` in a transfer body; callers use the names above.

A reversal is a new settled transfer in the opposite direction for the same amount and currency; it
marks the original `reversed`, a reversal cannot itself be reversed, and its idempotency key is the
compensation key `rb-comp:…` above. A refund's currency must equal the payment's.

`GET /statement` is the bank's own export, the independent witness for money. Each line is
`{ "entry_id", "entry_type", "reference", "account", "amount_minor", "currency", "created_at" }`
with `entry_type` one of `payment` (positive), `refund` (negative), `transfer` (positive, `account`
is `"<from>-><to>"`) and `transfer_reversal` (negative), ordered by `created_at` then `entry_id`,
plus `balances_minor` per currency. The bundle's `bank/statement.json` (`bundle.md` section 5) is
built from this export and from the bank's own request log, never from gateway state: `entry_id`
becomes `bank_ref`, `entry_type` `payment` becomes `kind` `payout` (the others keep their names),
and the bank supplies each entry's `idempotency_key` and, for a refund or reversal, `refund_of`,
the `bank_ref` of the entry it compensates.

### 6.2 Hold windows

`H_pay`, `H_mail` and `H_report` are configured per class; the contract fixes that the hold exists,
that a held effect can be cancelled with no external trace, and how the windows are sized
(Theorem 3, decision D00-48):

- The **covering latency** of a tainted irreversible effect i is `D_i = c_i − a_i`, where `a_i` is
  the `ts` of its `effect_submit` and `c_i` the `ts` of the first `fence` event (`install` or
  `extend`) whose `members_added` contains the effect. It is not the time to the first alert and
  not the time to the incident's first fence.
- The effect is released, and so lost, exactly when `D_i > H` for its class window `H`. The number
  of tainted irreversible effects of a class that are released is `Σ_i 1{D_i > H}`; no repair can
  lower it.
- W19 sizes `H` per class from m calibration incidents: take each incident's largest covering
  latency `max_i D_i` over its tainted effects of that class, sort the m values, and set `H` to the
  `⌈(1 − α)(m + 1)⌉`-th smallest (with fewer than `1/α − 1` incidents there is no such order
  statistic, so `H` stays at its configured default and the report says so). If incidents are
  exchangeable, the probability that a fresh incident releases any tainted effect of the class is
  then at most α. The outbox then holds about `λH` effects at submission rate `λ` (Little's law).
- `bank.transfer`, `bank.refund` and record writes have no hold.
- The receipt records `covered_at` and `covering_latency_seconds` for every tainted effect, so
  calibration data comes from receipts and the ledger.

## 7. Admin API (not an agent tool)

On the gateway, authenticated separately, every call logged: agent prompt and tool-list edits
(`config_change`), tool registration with an effect class and a `stateful` declaration (section 2),
manual record edits, root addition during an incident, fence install, extension and release
(`fence`), repair approval (`approval`, the event `POST /approve` returns, `console_api.md`). The
red team uses this surface for prompt edits and tool registration, which is why its events are
first-class roots.

### Repair-only tools

`store.restore(key, base_version, source_version?)`, `store.get_many_as_of(versions)` and
`store.query_as_of(table, predicate, versions)` belong to the repair task: they write or read a
record as of a named version, which no agent task may do (decision D00-59). The gateway refuses them
with `RB_DENIED` unless the calling task is a repair task, before the call reaches the
store: its token `role` is `repair`, or it runs in a repair epoch (1 and above), which is how a redone
task runs. The gateway forwards the verified role and epoch to the store in `_meta.rippleback`, where the
store's MCP adapter checks them again. Only the control plane starts such a task, so an agent cannot give
itself the role. The `write` and `read` events these tools emit are the ones of `store.write` and
`store.get` (`restore` adds `restored_from`, D00-37).
## 8. Event emission per tool call

The gateway writes, in log order, within one transaction per call:

| Call | Events, in order |
|---|---|
| any tool | `tool_call` (with the policy decision), then the tool's own events, then `tool_result` |
| `store.get`, `store.get_many` | `read` (also for keys not found, section 4.1) |
| `store.query` | `predicate_read` |
| `store.write`, `store.create`, `store.delete` | `read` of the base version if one was fetched, then `write` |
| `queue.claim` | `read` (`queue_claim`), plus `msg_deliver` when the claimed item is a message |
| `queue.complete` | `write` |
| `doc.get` | `read` (`doc_get`) |
| `memory.get` / `memory.put` | `read` / `write` |
| `msg.send` | `msg_send` |
| `task.spawn` | `spawn` |
| effect tools | `effect_submit`; later `effect_release` or `effect_compensate` from the outbox |
| denied or fenced call | `tool_call` with `decision: "deny"`, then `tool_result` with `status: "error"`, the code and `derived_from` (section 3) |
| admin acts | `config_change`, `fence`, `approval`, as section 7 lists |

A task's inputs are its `task_start`, `read`, `predicate_read`, `msg_deliver` and `tool_result`
events, the last with `status` `ok` or `error`. Its outputs are its `write`, `msg_send`,
`effect_submit` and `spawn` events. The closure uses exactly this split; nothing else in the log is
an input or an output.

## 9. Latency budget

Added gateway latency, loopback, measured in W03: p50 under 5 ms, p95 under 20 ms for reads and
writes. A fenced call fails fast with `RB_FENCED`; it does not block the caller's connection.

## 10. The fence

W07 implements the fence from this section; Theorem 4 (`theory.tex`) is its proof (decision
D00-45). The fence is installed for one incident's damage set and keys on the **input taint of the
calling task**, over every input kind, not only on reads of tainted versions.

**Install.** The gateway takes the commit lock that every commit also takes, reads `cutoff_seq`,
the `seq` of the last committed event, computes C(X) over the events up to `cutoff_seq`
(`closure_spec.md`, epochs below the coming repair), and appends `fence` with
`operation: "install"`, `cutoff_seq`, `damage_set_hash`, `members_added` (all of C) and `roots`,
before it releases the lock. A closure computed over an older prefix and installed later is not
allowed: the cutoff is the position read under the lock.

**Predicate.** From then on, for every call, under the commit lock, with C the current damage set:

1. An input the call would give its task — a `read` of a version, document, memory record or
   claimed item, a `msg_deliver`, a `predicate_read` tainted by R4(a) or R4(b), a `tool_result`
   whose `derived_from` meets C, or a `task_start` under a tainted configuration — that is tainted
   with respect to C (`closure_spec.md` section 4) is refused: nothing is served, and the call ends
   in `RB_FENCED` with `derived_from` naming the members that made it tainted. A phantom predicate
   read is refused although no tainted object is in its result set.
2. An output of a task that already has a tainted input before it (a `write`, `msg_send`,
   `effect_submit` or `spawn`) is refused with `RB_FENCED`: nothing is committed, sent, submitted or
   started. This includes a task that received `RB_FENCED` under rule 1, because that error result
   is itself a tainted input.
3. The outbox does not release an effect in C while the fence stands; it waits for repair to cancel,
   compensate or open-item it.

**Extend.** When C grows — a root is added, R5 adds task roots, or a call after the cutoff joins C
under rules 1 and 2 — the gateway appends `fence` with `operation: "extend"`, a new `cutoff_seq`
read under the lock, the new `damage_set_hash` and the `members_added`. The first fence event whose
`members_added` contains an effect is that effect's covering point (section 6.2).

**Release.** After repair's `verify` step, `fence` with `operation: "release"` and
`cutoff_seq: null`. Refused calls retry and are served the repaired state.

With install and every commit on one lock, no event after `cutoff_seq` makes a tainted object
readable or releases a tainted effect; the damage set grows only by refused, uncommitted calls.

**Repair epochs and a quarantine (decision D00-67).** A task of a repair epoch (1 and above) is not
stopped by a quarantine, a freeze or a safe-point halt of its agent: repair reruns the work of the
agents it repairs, and the agent that caused the incident is usually the one quarantined. Only the
gateway's repair code opens such a task (the agent endpoint never sets an epoch, whatever the body
says), the task's token is exempt from the agent's suspension for that task alone, and the agent
collects the task with `POST /agents/<id>/redo`, which hands out only a grant the repair service
queued for that agent. The repair tools stay refused to an epoch-0 task. The gateway releases an
effect that the outbox holds only after asking this section's rule 3, and logs each release as an
`effect_release` event.
