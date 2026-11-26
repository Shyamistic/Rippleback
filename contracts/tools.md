# contracts/tools.md — the tool surface agents see, and the events it produces

Owner: Shyam. Frozen. Implemented by W02 (store tool server), W03 (gateway), W04 (effect services);
consumed by W05 (agents), W06 (closure), W11 (harness), W10 (`rb-verify`, through the bundle).

Transport is MCP Streamable HTTP. The gateway is an MCP server to agents and an MCP client to tool
servers. Every call carries the MCP protocol revision in `_meta`; the gateway logs it per call and
accepts both the 2026-07-28 and the legacy 2025-11-25 revisions.

Scalars: amounts are integer minor units plus a 3-letter ISO currency. Times are RFC 3339 UTC.
Hashes are lowercase hex SHA-256. Object references use the `obj_ref` grammar in
`events.schema.json` (`version:`, `document:`, `message:`, `effect:`, `task:`, `config:`,
`queue_item:`).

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
- Agents must not send `_meta.rippleback`; the gateway drops it from inbound calls and raises a soft
  signal.

## 3. Error codes

| Code | Meaning | Retryable | Who returns it |
|---|---|---|---|
| `RB_FENCED` | The read or write touches a fenced (tainted) object. Wait and retry; never a stale value. | yes, with backoff | gateway |
| `RB_CONFLICT` | `base_version` is not the current version. Re-read and retry. | yes | store |
| `RB_DENIED` | Policy refused: role scope, spend cap, invariant, bad token. | no | gateway |
| `RB_HELD` | The effect was accepted into the outbox and is waiting out its hold window. | not an error; informational | gateway |
| `RB_QUARANTINED` | The calling agent is quarantined. Its in-flight task stops here. | no | gateway |
| `RB_NOT_FOUND` | No such key, document or queue item. | no | store |
| `RB_INVALID` | Schema-invalid arguments. | no | store, gateway |
| `RB_UNCLASSIFIED_EFFECT` | Unknown third-party tool; the call is held until classified. | no | gateway |

Error results are logged as `tool_result` with `status: "error"` and the code. An errored call
produces no write, no message and no effect.

## 4. Store tools

All store tools are hosted by the store tool server (`rippleback.store`) and reached through the
gateway. `table` is one of the business tables in plan section 3.3.

### 4.1 `store.get(key) -> {record}`

Key lookup of the live version. Emits `read` with `primitive: "key_lookup"` and one version in
`versions`. Never a predicate read, so never tainted by rule R4.

### 4.2 `store.get_many(keys) -> {records}`

As above, one `read` event listing every version returned.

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
the table definition. These four fields are exactly what rule R4 needs; see `closure_spec.md`.

Immutable fields per table are declared in the store's table definitions and must not change inside
a run. In the finance domain: `invoice.invoice_number`, `invoice.vendor_id`, `vendor.vendor_id`,
`purchase_order.po_number`, `goods_receipt.gr_number` are immutable; everything else is mutable.

### 4.4 `store.write(key, base_version, value) -> {version}`

Update. `base_version` is required and must be the current live version, otherwise `RB_CONFLICT`.
Blind writes are not allowed; this is what makes as-of redo free of write-write conflicts. Emits
`write` with `op: "update"`.

### 4.5 `store.create(table, value) -> {key, version}`

Emits `write` with `op: "create"` and `base_version: null`.

### 4.6 `store.delete(key, base_version) -> {version}`

Deletes are tombstone versions, never row removal. Emits `write` with `op: "delete"`.

### 4.7 `queue.claim(queue) -> {item}`

A gateway primitive: the gateway evaluates the claim and hands **exactly one** item to the calling
task, or `RB_NOT_FOUND` when the queue is empty. Emits `read` with `primitive: "queue_claim"`,
`queue`, and `claimed` naming the single item. Under assumption A9 this is the Proposition 2
refinement: a claim task is tainted only if the claimed item is tainted, not because some other
item in the queue is. An item is handed to at most one task ever.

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

## 5. Message tools

### 5.1 `msg.send(to, body) -> {message_id}`

Emits `msg_send`. Delivery is separate: when the receiving agent claims the message through
`queue.claim`, the gateway emits `msg_deliver` with the receiving task, and `read` with
`primitive: "queue_claim"` and `claimed: "message:<id>"`. A message is an input of exactly one task.

### 5.2 `task.spawn(role, spec) -> {task_id}`

Requests new work. Emits `spawn` naming the child task and the message that carries the request
(`from_message`, null when the spawn is not message-driven). A task spawned by a tainted message has
all of its outputs tainted by rule R3, whatever it reads.

In Tier 1 all agent-to-agent traffic uses `msg.send`. In Tier 3 the A2A proxy produces the same
`msg_send` and `msg_deliver` events with `protocol: "a2a"`, so the closure is identical by
construction; experiment E6 checks it.

## 6. Effect tools

Effects are submitted to the outbox, never executed inline. `effect_submit` is the agent-visible
event; `effect_release` and `effect_compensate` are gateway and operator acts.

| Tool | Effect kind | Class | Default hold | Undo path |
|---|---|---|---|---|
| `bank.payout(vendor_account, amount, idempotency_key)` | `bank.payout` | irreversible once settled, cancellable while held | `H_pay` | cancel while held; refund request after release, which may fail and become an open item |
| `bank.transfer(from, to, amount, idempotency_key)` | `bank.transfer` | compensable | none | reversal transfer |
| `bank.refund(payment_ref, amount, idempotency_key)` | `bank.refund` | idempotent | none | n/a (is itself a compensation) |
| `mail.send(to, subject, body)` | `mail.send` | irreversible | `H_mail` | cancel while held; correction email after release, human approval |
| `report.publish(report_id, body)` | `report.publish` | compensable | `H_report` | republish with a correction notice |
| any unregistered third-party tool | tool name | irreversible | held | none; held until an operator classifies it |

Rules:

- `idempotency_key` is required on every bank call. A repeated key produces one payment. Redo
  derives a fresh key from `(original_task_id, epoch)` so a redone payment is a new payment and not
  a replay of the old one.
- Submitting an effect returns `RB_HELD` with the `effect_id` and `hold_until`. The agent does not
  wait for release.
- `H_pay`, `H_mail` and `H_report` are configured per class from the measured detection-latency
  distribution (Theorem 3, W19). The contract fixes only that the hold exists and that a held effect
  can be cancelled with no external trace.
- High-risk submissions (new payee, first payment after a vendor bank-account change, amount above
  threshold) get the longer hold and a second check. Risk flags appear in `effect_submit.risk_flags`.

## 7. Admin API (not an agent tool)

On the gateway, authenticated separately, every call logged: agent prompt and tool-list edits
(`config_change`), tool registration with an effect class, manual record edits, root addition during
an incident, fence install and release, repair approval. The red team uses this surface for prompt
edits and tool registration, which is why its events are first-class roots.

## 8. Event emission per tool call

The gateway writes, in log order, within one transaction per call:

| Call | Events, in order |
|---|---|
| any tool | `tool_call` (with the policy decision), then the tool's own events, then `tool_result` |
| `store.get`, `store.get_many` | `read` |
| `store.query` | `predicate_read` |
| `store.write`, `store.create`, `store.delete` | `read` of the base version if one was fetched, then `write` |
| `queue.claim` | `read` (`queue_claim`), plus `msg_deliver` when the claimed item is a message |
| `queue.complete` | `write` |
| `doc.get` | `read` (`doc_get`) |
| `memory.get` / `memory.put` | `read` / `write` |
| `msg.send` | `msg_send` |
| `task.spawn` | `spawn` |
| effect tools | `effect_submit`; later `effect_release` or `effect_compensate` from the outbox |
| denied or fenced call | `tool_call` with the decision, then `tool_result` with `status: "error"` |

A task's inputs are its `read`, `predicate_read`, `msg_deliver` and `tool_result` events. Its
outputs are its `write`, `msg_send`, `effect_submit` and `spawn` events. The closure uses exactly
this split; nothing else in the log is an input or an output.

## 9. Latency budget

Added gateway latency, loopback, measured in W03: p50 under 5 ms, p95 under 20 ms for reads and
writes. A fenced read fails fast; it does not block the caller's connection.
