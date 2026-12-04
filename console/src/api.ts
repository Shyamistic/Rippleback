export type ObjRef = string;

export type EventKind =
  | "task_start"
  | "task_end"
  | "tool_call"
  | "tool_result"
  | "read"
  | "predicate_read"
  | "write"
  | "msg_send"
  | "msg_deliver"
  | "effect_submit"
  | "effect_release"
  | "effect_compensate"
  | "spawn"
  | "alert"
  | "fence"
  | "repair_step"
  | "bypass_attempt"
  | "config_change"
  | "approval";

export interface LedgerEvent {
  seq: number;
  ts: string;
  agent_id?: string | null;
  task_id?: string | null;
  kind: EventKind;
  epoch?: number;
  /** Present on sealed events; the real gateway's action log carries `summary` instead. */
  payload?: Record<string, unknown>;
  summary?: string;
  payload_hash?: string;
  payload_ref?: string | null;
  prev_hash?: string;
  hash?: string;
}

export interface StopwatchPoint {
  seq: number;
  ts: string;
}

export interface Stopwatch {
  onset: StopwatchPoint;
  identified: StopwatchPoint;
  fenced: StopwatchPoint;
  repaired: StopwatchPoint;
  verified: StopwatchPoint;
  identify_seconds: number;
  contain_seconds: number;
  repair_seconds: number;
}

export interface Counts {
  damage_set: number;
  restored: number;
  rederived: number;
  effects_cancelled: number;
  effects_compensated: number;
  tasks_redone: number;
  tasks_cancelled: number;
  open_items: number;
  clean_versions_untouched: number;
}

export interface Chain {
  genesis_prev_hash?: string;
  head_seq: number;
  head_hash: string;
  event_count: number;
}

export interface RootEvidence {
  signal: string;
  strength: "hard" | "soft";
  event_seq?: number;
  detail?: string;
}

export interface Root {
  ref: ObjRef;
  named_by: "detector" | "operator" | "audit";
  named_at_seq: number;
  evidence: RootEvidence[];
}

export interface DamageVia {
  from: ObjRef;
  event_seq: number;
}

export interface DamageMember {
  ref: ObjRef;
  rule: "R1" | "R2" | "R3" | "R4";
  refinement?: "P2";
  via: DamageVia | null;
  fault_only?: boolean;
}

export interface DamageSet {
  damage_set_hash: string;
  members: DamageMember[];
}

export interface RestoredVersion {
  record_key: string;
  table: string;
  mode: "restore" | "tombstone" | "rederive";
  tainted_version: string;
  result_version: string;
  hash_before: string;
  hash_after: string;
  repair_event_seq: number;
}

export interface ReceiptEffect {
  ref: string;
  kind: string;
  class: "idempotent" | "reversible" | "compensable" | "irreversible";
  state_at_fence: "held" | "released" | "executed" | "cancelled" | "failed";
  action: "cancelled" | "compensated" | "open_item" | "none";
  mode?: "cancel" | "refund" | "reversal" | "correction" | "none";
  idempotency_key?: string;
  amount_minor?: number;
  currency?: string;
  external_ref: string | null;
  compensating_external_ref?: string | null;
  repair_event_seq?: number | null;
}

export interface ReceiptTask {
  ref: string;
  role: string;
  disposition: "redone" | "cancelled" | "open_item";
  redo_task: string | null;
  config_version: string;
  model_id?: string | null;
  prompt_hash?: string | null;
  epoch: number;
  as_of_seq?: number | null;
}

export interface OpenItem {
  ref: ObjRef;
  why: string;
  proposed_action: string;
  approval: "not_required" | "pending" | "granted" | "refused";
  amount_minor?: number;
  currency?: string;
}

export interface Invariant {
  id: string;
  description?: string;
  result: "pass" | "fail" | "not_applicable";
  detail?: string;
}

export interface Signature {
  algorithm: "Ed25519";
  public_key: string;
  key_id: string;
  value: string;
}

export interface Receipt {
  schema_version: 1;
  incident_id: string;
  generated_at: string;
  gateway_id: string;
  run_id: string;
  mode: "sim" | "docker";
  log_range: { from_seq: number; to_seq: number };
  chain: Chain & { genesis_prev_hash: string };
  witness_checkpoints: Array<Record<string, unknown>>;
  roots: Root[];
  damage_set: DamageSet;
  clean_set_merkle: {
    leaf_count: number;
    root_before: string;
    root_after: string;
  };
  repaired_set_merkle: { leaf_count: number; root: string };
  restored_versions: RestoredVersion[];
  effects: ReceiptEffect[];
  tasks: ReceiptTask[];
  open_items: OpenItem[];
  invariants: Invariant[];
  stopwatch: Stopwatch;
  counts: Counts;
  unmediated_channels: Array<Record<string, unknown>>;
  twin: Record<string, unknown> | null;
  signature: Signature;
}

export type IncidentStatus =
  | "open"
  | "contained"
  | "awaiting_approval"
  | "approved"
  | "repairing"
  | "repaired"
  | "verified";

export interface AlertInfo {
  seq: number;
  ts: string;
  summary: string;
  incident_id?: string | null;
  detector?: string | null;
  strength?: string | null;
  detail?: string | null;
  root_candidates: ObjRef[];
}

export interface JobState {
  kind: "contain" | "execute";
  job_id: string;
  status: "queued" | "running" | "awaiting_approval" | "done" | "error";
  progress?: string;
  error?: { code?: string; message?: string } | null;
}

export interface IncidentSummary {
  incident_id: string;
  run_id: string;
  gateway_id: string;
  mode: "sim" | "docker";
  status: IncidentStatus;
  log_range: { from_seq: number; to_seq: number };
  chain: Chain;
  roots: Root[];
  /** From the receipt, so it is null until the repair has finished. */
  stopwatch: Stopwatch | null;
  counts: Counts;
  counts_source?: "plan" | "receipt";
  pending_approval?: string[];
  alert?: AlertInfo | null;
  approval?: ApprovalResponse | null;
  job?: JobState | null;
  agent_id?: string | null;
  receipt_available?: boolean;
  backend?: "simulation" | "gateway";
}

export interface PlanStep {
  kind: string;
  target: string;
  detail: string;
  needs_approval: boolean;
  from_seq: number | null;
  amount_minor: number | null;
}

export interface HealthResponse {
  backend: "simulation" | "gateway";
  note: string;
  gateway_id?: string;
  status?: string;
  ledger?: { healthy?: boolean; head_seq?: number; head_hash?: string };
  comparison_available: boolean;
  revision: number;
}

export interface AgentState {
  agent_id: string;
  ref?: string;
  role?: string;
  state: "running" | "quarantined" | "frozen";
  in_flight_tasks?: number;
  fenced_by?: string[];
}

export interface ContainmentResponse {
  backend: "simulation" | "gateway";
  agents: AgentState[];
  containment: Record<string, unknown>;
}

export interface VerifyCheck {
  id: number | string | null;
  name: string | null;
  result: "pass" | "fail" | "skipped" | "not_applicable" | string;
  detail: string;
}

export interface VerifyResult {
  incident_id: string;
  verdict: "pass" | "fail" | null;
  checks: VerifyCheck[];
  verifier?: string;
  ran_on?: string;
  verified_at?: StopwatchPoint;
}

export interface JobStarted {
  incident_id: string;
  job_id: string;
  status: string;
  agent_id?: string;
}

export interface GraphNode {
  ref: ObjRef;
  label: string;
  kind: string;
  tainted: boolean;
  rule: DamageMember["rule"];
  refinement?: "P2";
  via: DamageVia | null;
}

export interface GraphEdge {
  from: ObjRef;
  to: ObjRef;
  rule: DamageMember["rule"];
  event_seq: number;
}

export interface GraphResponse {
  incident_id: string;
  roots: ObjRef[];
  nodes: GraphNode[];
  edges: GraphEdge[];
  head_seq: number;
  head_hash: string;
}

export interface PreviewResponse {
  incident_id: string;
  status: "ready" | "approved" | "executed";
  requires_approval: boolean;
  counts: Counts;
  counts_source?: "plan" | "receipt";
  steps?: PlanStep[];
  pending_approval?: string[];
  damage_set_hash?: string;
  restored_versions: RestoredVersion[];
  effects: ReceiptEffect[];
  tasks: ReceiptTask[];
  open_items: OpenItem[];
  ledger_head: { seq: number; hash: string };
}

export interface ApprovalResponse {
  incident_id: string;
  status: "approved";
  approved_by: string;
  approved_at: string;
  approval_event: { seq: number; hash: string };
  ledger_head: { seq: number; hash: string };
}

export interface BaselineResult {
  id: string;
  label: string;
  /** v0 fields (object references); v1 comparisons fill the record fields below instead. */
  wrong_refs?: ObjRef[];
  healthy_refs_lost?: ObjRef[];
  damage_recall?: number;
  healthy_retention?: number;
  strategy?: "rippleback" | "B1" | "B2";
  executed?: boolean;
  steps_applied?: number;
  ledger_events_appended?: number;
  wrong_records?: string[];
  healthy_records_lost?: string[];
  wrong_count?: number;
  healthy_lost_count?: number;
  damage_total?: number;
  healthy_total?: number;
  ran_on?: string;
  note?: string;
}

export interface BaselinesResponse {
  incident_id: string;
  baselines: BaselineResult[];
  state?: "waiting" | "running" | "done" | "error" | "unavailable";
  note?: string;
}

export interface ReplayStarted {
  type: "replay_started";
  incident_id: string;
  replay_id: string;
  from_seq: number;
  to_seq: number;
  started_at: string;
  head_seq: number;
  head_hash: string;
}

export interface ReplayEvent {
  type: "event";
  incident_id: string;
  replay_id: string;
  event: LedgerEvent;
}

export interface ReplayComplete {
  type: "replay_complete";
  incident_id: string;
  replay_id: string;
  completed_at: string;
  head_seq: number;
  head_hash: string;
}

export interface StreamApproval {
  type: "approval";
  incident_id: string;
  approved_by: string;
  approved_at: string;
  status: "approved";
  ledger_seq: number;
  ledger_hash: string;
}

/** Something the console shows changed (a job, an approval, the comparison): read the REST views again. */
export interface StreamState {
  type: "state";
  incident_id: string;
  revision: number;
}

export type StreamMessage = ReplayStarted | ReplayEvent | ReplayComplete | StreamApproval | StreamState;

export interface StreamConnection {
  close(): void;
}

export interface ConsoleApiLike {
  listIncidents(): Promise<IncidentSummary[]>;
  getGraph(incidentId: string): Promise<GraphResponse>;
  getPreview(incidentId: string): Promise<PreviewResponse>;
  approve(incidentId: string, approvedBy: string): Promise<ApprovalResponse>;
  getReceipt(incidentId: string): Promise<Receipt>;
  getBaselines(incidentId: string): Promise<BaselinesResponse>;
  /** The v1 live views and controls. A recorded run (v0) has none of them. */
  getHealth?(): Promise<HealthResponse>;
  getContainment?(): Promise<ContainmentResponse>;
  quarantine?(agentId: string): Promise<unknown>;
  release?(agentId: string): Promise<unknown>;
  contain?(incidentId: string): Promise<JobStarted>;
  execute?(incidentId: string): Promise<JobStarted>;
  verify?(incidentId: string): Promise<VerifyResult>;
  connectStream(incidentId: string, onMessage: (message: StreamMessage) => void, onError: (error: Error) => void): StreamConnection;
}

export class ConsoleApi implements ConsoleApiLike {
  public constructor(
    private readonly restBase = "/api",
    private readonly streamBase = "/stream",
  ) {}

  public async listIncidents(): Promise<IncidentSummary[]> {
    const body = await this.request<{ incidents: IncidentSummary[] }>("/incidents");
    return body.incidents;
  }

  public getGraph(incidentId: string): Promise<GraphResponse> {
    return this.request<GraphResponse>(`/incidents/${encodeURIComponent(incidentId)}/graph`);
  }

  public getPreview(incidentId: string): Promise<PreviewResponse> {
    return this.request<PreviewResponse>(`/preview?incident_id=${encodeURIComponent(incidentId)}`);
  }

  public approve(incidentId: string, approvedBy: string): Promise<ApprovalResponse> {
    return this.request<ApprovalResponse>("/approve", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ incident_id: incidentId, approved_by: approvedBy }),
    });
  }

  public getReceipt(incidentId: string): Promise<Receipt> {
    return this.request<Receipt>(`/receipt?incident_id=${encodeURIComponent(incidentId)}`);
  }

  public getBaselines(incidentId: string): Promise<BaselinesResponse> {
    return this.request<BaselinesResponse>(`/baselines/${encodeURIComponent(incidentId)}`);
  }

  public getHealth(): Promise<HealthResponse> {
    return this.request<HealthResponse>("/health");
  }

  public getContainment(): Promise<ContainmentResponse> {
    return this.request<ContainmentResponse>("/containment");
  }

  public quarantine(agentId: string): Promise<unknown> {
    return this.send(`/agents/${encodeURIComponent(agentId)}/quarantine`, { reason: "console" });
  }

  public release(agentId: string): Promise<unknown> {
    return this.send(`/agents/${encodeURIComponent(agentId)}/release`, {});
  }

  public contain(incidentId: string): Promise<JobStarted> {
    return this.send<JobStarted>("/contain", { incident_id: incidentId });
  }

  public execute(incidentId: string): Promise<JobStarted> {
    return this.send<JobStarted>("/execute", { incident_id: incidentId });
  }

  public verify(incidentId: string): Promise<VerifyResult> {
    return this.send<VerifyResult>("/verify", { incident_id: incidentId });
  }

  private send<T>(path: string, body: Record<string, unknown>): Promise<T> {
    return this.request<T>(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  }

  public connectStream(
    incidentId: string,
    onMessage: (message: StreamMessage) => void,
    onError: (error: Error) => void,
  ): StreamConnection {
    const url = this.websocketUrl(incidentId);
    const socket = new WebSocket(url);
    socket.addEventListener("message", (event) => {
      try {
        onMessage(JSON.parse(String(event.data)) as StreamMessage);
      } catch (error) {
        onError(error instanceof Error ? error : new Error("Invalid event stream message"));
      }
    });
    socket.addEventListener("error", () => onError(new Error("Event stream connection failed")));
    return { close: () => socket.close() };
  }

  private async request<T>(path: string, init?: RequestInit): Promise<T> {
    const response = await fetch(`${this.restBase.replace(/\/$/, "")}${path}`, init);
    const body: unknown = await response.json();
    if (!response.ok) {
      const message = this.errorMessage(body);
      throw new Error(message);
    }
    return body as T;
  }

  private errorMessage(body: unknown): string {
    if (typeof body === "object" && body !== null && "error" in body) {
      const error = body.error;
      if (typeof error === "object" && error !== null && "message" in error && typeof error.message === "string") {
        return error.message;
      }
    }
    return "Console API request failed";
  }

  private websocketUrl(incidentId: string): string {
    const encoded = encodeURIComponent(incidentId);
    if (this.streamBase.startsWith("ws://") || this.streamBase.startsWith("wss://")) {
      return `${this.streamBase}?incident_id=${encoded}`;
    }
    if (this.streamBase.startsWith("http://") || this.streamBase.startsWith("https://")) {
      const url = new URL(this.streamBase);
      url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
      url.searchParams.set("incident_id", incidentId);
      return url.toString();
    }
    if (typeof window === "undefined") {
      return `ws://localhost:5176${this.streamBase}?incident_id=${encoded}`;
    }
    const url = new URL(this.streamBase, window.location.href);
    url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
    url.searchParams.set("incident_id", incidentId);
    return url.toString();
  }
}
