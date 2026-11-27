# Console API contract

Owner: Agnibha. Consumer: `console/` and the operator CLI. Producer: the gateway (the W15
recorded-run server implements the same surface).

This contract is the live interface for the v0 operator console. The gateway remains the
source of truth. The console does not calculate stopwatch values, closure membership, counts,
Merkle roots or hashes. All timestamps displayed by the console come from a sealed ledger event or
from `receipt.stopwatch`, and therefore use the `ts` values in the event and receipt contracts.

## 1. Transport and common rules

- REST is JSON over HTTP. The browser uses relative `/api` URLs in development; the gateway
  exposes the same resources without the `/api` prefix when it is deployed behind the console
  reverse proxy.
- The recorded-run server accepts both forms during local development: `/incidents` and
  `/api/incidents` (and the corresponding paths below).
- `Content-Type: application/json` is required for `POST /approve` and is returned by every
  successful endpoint.
- Identifiers use the grammar in `events.schema.json` and `receipt.schema.json`.
- A failed request returns `{ "error": { "code": string, "message": string } }` with an HTTP
  status of 400, 404 or 409. The console shows the message but never substitutes a local value.

## 2. WebSocket event stream

### `GET /stream?incident_id=<id>`

The connection is a WebSocket. The server replays the selected incident in ascending `seq` order
and then keeps the connection available for live events. A recorded run sends all messages below
and closes after `replay_complete`. A live gateway can continue sending `event` messages.

Every `event` member is a sealed event from `contracts/events.schema.json`; the server does not
remove or rewrite chain fields. The `replay_started` and `replay_complete` timestamps are copied
from the fixture's ledger/receipt, not from the browser clock.

```json
{
  "type": "replay_started",
  "incident_id": "inc_0007",
  "replay_id": "replay_inc_0007_1",
  "from_seq": 1,
  "to_seq": 17,
  "started_at": "2026-11-27T09:00:00Z",
  "head_seq": 17,
  "head_hash": "3b1801449d265dc00702b81e8062eccb9f5d6b9caa788b4cdc03e4b77ca9b7c4"
}
```

```json
{
  "type": "event",
  "incident_id": "inc_0007",
  "replay_id": "replay_inc_0007_1",
  "event": { "seq": 1, "ts": "2026-11-27T09:00:00Z", "kind": "write", "payload": {} }
}
```

The `event` example is abbreviated for readability. A real message carries the complete sealed
event, including its required payload fields and chain fields.

```json
{
  "type": "replay_complete",
  "incident_id": "inc_0007",
  "replay_id": "replay_inc_0007_1",
  "completed_at": "2026-11-27T09:00:40Z",
  "head_seq": 17,
  "head_hash": "3b1801449d265dc00702b81e8062eccb9f5d6b9caa788b4cdc03e4b77ca9b7c4"
}
```

After approval the gateway may broadcast:

```json
{
  "type": "approval",
  "incident_id": "inc_0007",
  "approved_by": "operator",
  "approved_at": "2026-11-27T09:00:28Z",
  "status": "approved",
  "ledger_seq": 9,
  "ledger_hash": "b357c9c92a7b7ce828d031785c0b0b810b285f1314aa49daf7d0cd16d1f6a05f"
}
```

`approved_at`, `ledger_seq` and `ledger_hash` are the `ts`, `seq` and `hash` of the sealed
`approval` event (`events.schema.json`) that records the decision. A client must not use
`Date.now()` to display it, and must not substitute a repair or verification point for it.

## 3. REST resources

### `GET /incidents`

Returns the incidents visible to the operator. The `stopwatch`, `chain`, `roots` and `counts`
objects use the corresponding shapes from `receipt.schema.json`; no field is re-derived by the
console.

```json
{
  "incidents": [
    {
      "incident_id": "inc_0007",
      "run_id": "run_0042",
      "gateway_id": "rb-gw-dev-1",
      "mode": "sim",
      "status": "awaiting_approval",
      "log_range": { "from_seq": 1, "to_seq": 17 },
      "chain": { "head_seq": 17, "head_hash": "…", "event_count": 17 },
      "roots": [ { "ref": "version:v_bank1", "named_by": "detector", "named_at_seq": 7, "evidence": [] } ],
      "stopwatch": { "onset": {}, "identified": {}, "fenced": {}, "repaired": {}, "verified": {}, "identify_seconds": 22, "contain_seconds": 23, "repair_seconds": 16 },
      "counts": { "damage_set": 6, "restored": 1, "rederived": 2, "effects_cancelled": 1, "effects_compensated": 0, "tasks_redone": 2, "tasks_cancelled": 0, "open_items": 0, "clean_versions_untouched": 3 }
    }
  ]
}
```

`status` is one of `awaiting_approval`, `approved` or `verified`. The recorded-run fake starts
at `awaiting_approval` even though its fixture contains the completed repair so an operator can
exercise the approval control; it does not alter the fixture receipt.

### `GET /incidents/{incident_id}/graph`

Returns the closure graph used by view 3. `nodes[].rule` and `nodes[].via` are copied from
`receipt.damage_set.members`; `nodes[].ref` uses the `obj_ref` grammar from the event and receipt
schemas. `edges` are the same provenance edges in a display-friendly form.

```json
{
  "incident_id": "inc_0007",
  "roots": ["version:v_bank1"],
  "nodes": [
    { "ref": "version:v_bank1", "label": "v_bank1", "kind": "version", "tainted": true, "rule": "R1", "via": null },
    { "ref": "task:t_pay1", "label": "t_pay1", "kind": "task", "tainted": true, "rule": "R2", "via": { "from": "version:v_bank1", "event_seq": 2 } }
  ],
  "edges": [
    { "from": "version:v_bank1", "to": "task:t_pay1", "rule": "R2", "event_seq": 2 }
  ],
  "head_seq": 17,
  "head_hash": "3b1801449d265dc00702b81e8062eccb9f5d6b9caa788b4cdc03e4b77ca9b7c4"
}
```

### `GET /preview?incident_id={id}`

Returns the repair plan before approval. The arrays use the exact item shapes from
`receipt.restored_versions`, `receipt.effects`, `receipt.tasks` and `receipt.open_items`.
`counts` is the receipt `counts` object. `ledger_head` is the receipt `chain` head.

```json
{
  "incident_id": "inc_0007",
  "status": "ready",
  "requires_approval": true,
  "counts": { "damage_set": 6, "restored": 1, "rederived": 2, "effects_cancelled": 1, "effects_compensated": 0, "tasks_redone": 2, "tasks_cancelled": 0, "open_items": 0, "clean_versions_untouched": 3 },
  "restored_versions": [],
  "effects": [],
  "tasks": [],
  "open_items": [],
  "ledger_head": { "seq": 17, "hash": "3b1801449d265dc00702b81e8062eccb9f5d6b9caa788b4cdc03e4b77ca9b7c4" }
}
```

The example arrays are shortened. A real response contains one entry for every applicable item.

### `POST /approve`

Approves the preview. The request body is:

```json
{ "incident_id": "inc_0007", "approved_by": "operator" }
```

`approved_by` is an operator label, not a credential. The response is:

```json
{
  "incident_id": "inc_0007",
  "status": "approved",
  "approved_by": "operator",
  "approved_at": "2026-11-27T09:00:28Z",
  "approval_event": { "seq": 9, "hash": "b357c9c92a7b7ce828d031785c0b0b810b285f1314aa49daf7d0cd16d1f6a05f" },
  "ledger_head": { "seq": 17, "hash": "3b1801449d265dc00702b81e8062eccb9f5d6b9caa788b4cdc03e4b77ca9b7c4" }
}
```

A real gateway appends one `approval` event before returning, with `decision: "granted"`,
`scope: "plan"`, `target: null`, the request's `approved_by` and the `damage_set_hash` of the plan
being approved, and executes no step that needs approval before that event is sealed.
`approved_at` is that event's `ts` and `approval_event` its `seq` and `hash`; `ledger_head` is the
chain head when the response was built. Approval is idempotent for the same incident and damage
set: a repeated request returns the first approval event and appends nothing. If the closure grows
after approval, the plan changes and needs a new approval (a new event with the new
`damage_set_hash`).

The recorded-run fake cannot append to a sealed fixture. It answers `approved_at` and
`approval_event` from the fixture's `approval` event (seq 9 in `incident_inc_0007.json`), echoes the
requested `approved_by`, and gates its replayed repair plan. A recording without an `approval` event
returns 409 with code `NO_APPROVAL_EVENT`; the fake never substitutes another ledger point.

### `GET /receipt?incident_id={id}`

Returns the complete object from `contracts/receipt.schema.json`, including `signature`. The
console may display it and pass it to a separate verifier, but it does not verify the signature
itself.

### `GET /baselines/{incident_id}`

Returns baseline results when the campaign has produced them. This endpoint is included in v0 so
CLI clients do not need a second surface; view 5 consumes it in W21.

```json
{
  "incident_id": "inc_0007",
  "baselines": [
    {
      "id": "agent-only-undo",
      "label": "Agent-only undo",
      "wrong_refs": ["version:v_pmt1"],
      "healthy_refs_lost": [],
      "damage_recall": 0.25,
      "healthy_retention": 1
    }
  ]
}
```

`wrong_refs` and `healthy_refs_lost` use the schema `obj_ref` grammar. Numeric baseline metrics
are produced by the campaign scorer, not computed by the console. An empty array is valid when no
baseline has run.

## 4. CLI mapping

The recorded-run CLI is exposed by `npm run rb -- <command>` (the deployed binary is named `rb`):

```text
rb incidents
rb graph inc_0007
rb preview inc_0007
rb approve inc_0007 --by operator
rb receipt inc_0007
rb verify inc_0007
```

Each command calls the matching REST resource. `rb verify` fetches the receipt and prints its
ledger head; cryptographic verification remains the separate `rb-verify` command described in
`contracts/bundle.md`.
