import type {
  AgentState,
  BaselineResult,
  BaselinesResponse,
  ContainmentResponse,
  GraphResponse,
  IncidentSummary,
  LedgerEvent,
  VerifyResult,
} from "./api";

/**
 * The v1 views. Every time on screen is the `ts` of a ledger event or a receipt point, and every number
 * comes from the API: nothing here reads the browser clock or recomputes a count.
 */

export function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, (character) => {
    const entities: Record<string, string> = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
    return entities[character] ?? character;
  });
}

export const PHASES = [
  ["open", "Alert"],
  ["contained", "Contained"],
  ["awaiting_approval", "Plan ready"],
  ["approved", "Approved"],
  ["repaired", "Repaired"],
  ["verified", "Verified"],
] as const;

/** Position of a status in the phase order; `repairing` sits between approved and repaired. */
export function phaseIndex(status: IncidentSummary["status"]): number {
  if (status === "repairing") return 3;
  const found = PHASES.findIndex(([name]) => name === status);
  return found < 0 ? 0 : found;
}

export function renderPhases(status: IncidentSummary["status"]): string {
  const current = phaseIndex(status);
  return `<ol class="phases" data-testid="phases">${PHASES.map(
    ([, label], index) =>
      `<li class="phase ${index < current ? "phase-done" : index === current ? "phase-current" : ""}"><span class="phase-dot">${index + 1}</span>${escapeHtml(label)}${index === 3 && status === "repairing" ? " (running)" : ""}</li>`,
  ).join("")}</ol>`;
}

// ----- timeline ----------------------------------------------------------------------------------

export interface TimelineRow {
  label: string;
  ts: string;
  seq: number;
  detail: string;
  tone: "alert" | "contain" | "approve" | "repair" | "verify";
}

function text(event: LedgerEvent, key: string): string {
  const value = event.payload?.[key];
  return typeof value === "string" ? value : "";
}

export function timelineRows(events: LedgerEvent[], verification: VerifyResult | null): TimelineRow[] {
  const rows: TimelineRow[] = [];
  const alert = events.find((event) => event.kind === "alert");
  if (alert !== undefined) {
    rows.push({ label: "Alert raised", ts: alert.ts, seq: alert.seq, detail: alert.summary ?? "", tone: "alert" });
  }
  const fence = events.find((event) => event.kind === "fence");
  if (fence !== undefined) {
    rows.push({ label: "Fence installed", ts: fence.ts, seq: fence.seq, detail: fence.summary ?? "", tone: "contain" });
  }
  const approval = events.find(
    (event) => event.kind === "approval" && (event.payload === undefined || text(event, "decision") === "granted"),
  );
  if (approval !== undefined) {
    const by = text(approval, "approved_by");
    rows.push({ label: "Approval granted", ts: approval.ts, seq: approval.seq, detail: by === "" ? "" : `by ${by}`, tone: "approve" });
  }
  const steps = events.filter((event) => event.kind === "repair_step");
  const first = steps[0];
  const last = steps[steps.length - 1];
  if (first !== undefined && last !== undefined) {
    rows.push({ label: "Repair started", ts: first.ts, seq: first.seq, detail: first.summary ?? text(first, "step"), tone: "repair" });
    if (last.seq !== first.seq) {
      rows.push({ label: `Repair step ${steps.length} (latest)`, ts: last.ts, seq: last.seq, detail: last.summary ?? text(last, "step"), tone: "repair" });
    }
  }
  if (verification?.verified_at !== undefined) {
    rows.push({ label: "Receipt verified", ts: verification.verified_at.ts, seq: verification.verified_at.seq, detail: "rb-verify: all checks pass", tone: "verify" });
  }
  return rows.sort((a, b) => a.seq - b.seq);
}

export function renderTimeline(events: LedgerEvent[], verification: VerifyResult | null): string {
  const rows = timelineRows(events, verification);
  if (rows.length === 0) return '<p class="empty-state">No incident event has reached the ledger yet.</p>';
  return `<ol class="timeline" data-testid="incident-timeline">${rows
    .map(
      (row) =>
        `<li class="timeline-row tone-${row.tone}"><span class="timeline-dot" aria-hidden="true"></span><div><strong>${escapeHtml(row.label)}</strong><time datetime="${escapeHtml(row.ts)}">${escapeHtml(row.ts)}</time><span class="step-meta">ledger seq ${row.seq}${row.detail === "" ? "" : ` · ${escapeHtml(row.detail)}`}</span></div></li>`,
    )
    .join("")}</ol>`;
}

// ----- alert and root ----------------------------------------------------------------------------

export function renderAlert(incident: IncidentSummary): string {
  const alert = incident.alert;
  if (alert === undefined || alert === null) {
    return '<p class="empty-state" data-testid="alert-panel">No alert is recorded for this incident.</p>';
  }
  const roots = alert.root_candidates.length > 0 ? alert.root_candidates : incident.roots.map((root) => root.ref);
  return `<div class="alert-card" data-testid="alert-panel">
    <span class="metric-label">Alert at ledger seq ${alert.seq}</span>
    <time datetime="${escapeHtml(alert.ts)}">${escapeHtml(alert.ts)}</time>
    <p>${escapeHtml(alert.detail ?? alert.summary)}</p>
    ${alert.detector === undefined || alert.detector === null ? "" : `<span class="step-meta">detector: ${escapeHtml(alert.detector)}${alert.strength ? ` · ${escapeHtml(alert.strength)} signal` : ""}</span>`}
    <span class="metric-label">Root named</span>
    ${roots.map((root) => `<code class="root-ref">${escapeHtml(root)}</code>`).join("")}
  </div>`;
}

// ----- containment -------------------------------------------------------------------------------

function agentLane(agent: AgentState, selected: string | null): string {
  const mine = agent.agent_id === selected;
  return `<li class="agent-row ${mine ? "agent-selected" : ""}"><strong>${escapeHtml(agent.agent_id)}</strong><span class="status status-agent-${escapeHtml(agent.state)}">${escapeHtml(agent.state)}</span>${
    agent.fenced_by !== undefined && agent.fenced_by.length > 0 ? `<span class="step-meta">fenced by ${escapeHtml(agent.fenced_by.join(", "))}</span>` : ""
  }</li>`;
}

function countOf(value: unknown): number {
  if (Array.isArray(value)) return value.length;
  if (typeof value === "number") return value;
  if (typeof value === "object" && value !== null) return Object.keys(value).length;
  return 0;
}

export function renderContainment(
  incident: IncidentSummary,
  containment: ContainmentResponse | null,
  canControl: boolean,
  requiresApproval: boolean,
): string {
  const agent = incident.agent_id ?? null;
  const state = containment?.agents.find((candidate) => candidate.agent_id === agent)?.state ?? null;
  const status = incident.status;
  const fenced = phaseIndex(status) >= 1;
  const over = phaseIndex(status) >= 4;
  const disabled = (condition: boolean): string => (condition ? "" : "disabled");
  const controls = canControl
    ? `<div class="control-row">
        <button id="quarantine-agent" class="button button-secondary" type="button" ${disabled(agent !== null && state === "running" && !over)}>Quarantine ${escapeHtml(agent ?? "agent")}</button>
        <button id="release-agent" class="button button-secondary" type="button" ${disabled(agent !== null && state === "quarantined")}>Release</button>
        <button id="contain-incident" class="button button-primary" type="button" ${disabled(status === "open")}>Fence and plan repair</button>
      </div>`
    : "";
  return `<div data-testid="containment-panel">
    <p class="panel-intro">${fenced ? `Fence installed: the closure is held back from the network.` : "Nothing is fenced yet: the alert has not been acted on."}${containment === null ? "" : ` Open fences: ${countOf(containment.containment.fences)}.`}</p>
    <ul class="agent-list">${(containment?.agents ?? []).map((candidate) => agentLane(candidate, agent)).join("") || '<li class="muted">No agent state yet.</li>'}</ul>
    ${controls}
    ${requiresApproval && status === "awaiting_approval" ? `<p class="step-meta">Waiting for approval of ${incident.pending_approval?.length ?? 0} gated step(s).</p>` : ""}
  </div>`;
}

// ----- repair progress ---------------------------------------------------------------------------

export function renderRepairProgress(
  incident: IncidentSummary,
  planned: number,
  events: LedgerEvent[],
  canExecute: boolean,
): string {
  const steps = events.filter((event) => event.kind === "repair_step" || event.kind === "effect_compensate");
  const job = incident.job;
  const jobLine =
    job === undefined || job === null
      ? "No repair job has started."
      : `${job.kind === "contain" ? "Fence and plan" : "Execute"} job ${escapeHtml(job.job_id)}: <strong>${escapeHtml(job.status.replaceAll("_", " "))}</strong>${job.progress ? ` · ${escapeHtml(job.progress)}` : ""}${job.error ? ` · ${escapeHtml(job.error.message ?? job.error.code ?? "error")}` : ""}`;
  const share = planned > 0 ? Math.min(100, Math.round((steps.length / planned) * 100)) : 0;
  return `<div data-testid="repair-progress">
    <p>${jobLine}</p>
    <div class="progress" role="progressbar" aria-valuemin="0" aria-valuemax="${planned}" aria-valuenow="${steps.length}"><span style="width:${share}%"></span></div>
    <p class="step-meta">${steps.length} repair step event(s) in the ledger · ${planned} step(s) in the plan</p>
    ${canExecute ? `<button id="execute-repair" class="button button-primary" type="button" ${incident.status === "approved" ? "" : "disabled"}>Run repair</button>` : ""}
    <ol class="repair-steps">${steps
      .slice(-8)
      .map((event) => `<li><code>#${event.seq}</code> <time datetime="${escapeHtml(event.ts)}">${escapeHtml(event.ts)}</time> ${escapeHtml(event.summary ?? text(event, "step"))}</li>`)
      .join("")}</ol>
  </div>`;
}

// ----- the damage graph, drawn ------------------------------------------------------------------

const COLUMN = 250;
const ROW = 58;

export function renderGraphSvg(graph: GraphResponse): string {
  const depth = new Map<string, number>();
  const queue = [...graph.roots];
  for (const root of graph.roots) depth.set(root, 0);
  while (queue.length > 0) {
    const ref = queue.shift() as string;
    for (const edge of graph.edges) {
      if (edge.from === ref && !depth.has(edge.to)) {
        depth.set(edge.to, (depth.get(ref) ?? 0) + 1);
        queue.push(edge.to);
      }
    }
  }
  const rows = new Map<number, number>();
  const place = new Map<string, { x: number; y: number }>();
  for (const node of graph.nodes) {
    const column = depth.get(node.ref) ?? 0;
    const row = rows.get(column) ?? 0;
    rows.set(column, row + 1);
    place.set(node.ref, { x: 12 + column * COLUMN, y: 12 + row * ROW });
  }
  const columns = Math.max(1, ...[...place.values()].map((p) => (p.x - 12) / COLUMN + 1));
  const height = Math.max(1, ...rows.values()) * ROW + 24;
  const width = columns * COLUMN + 12;
  const edges = graph.edges
    .map((edge) => {
      const from = place.get(edge.from);
      const to = place.get(edge.to);
      if (from === undefined || to === undefined) return "";
      return `<line class="g-edge" x1="${from.x + 200}" y1="${from.y + 20}" x2="${to.x}" y2="${to.y + 20}" marker-end="url(#arrow)"><title>${escapeHtml(edge.rule)} at ledger seq ${edge.event_seq}</title></line>`;
    })
    .join("");
  const nodes = graph.nodes
    .map((node) => {
      const at = place.get(node.ref);
      if (at === undefined) return "";
      const label = node.label.length > 26 ? `${node.label.slice(0, 25)}…` : node.label;
      return `<g class="g-node ${node.tainted ? "g-tainted" : "g-clean"}${graph.roots.includes(node.ref) ? " g-root" : ""}" transform="translate(${at.x} ${at.y})"><rect width="200" height="40" rx="8"/><text x="10" y="16" class="g-kind">${escapeHtml(node.kind)} · ${escapeHtml(node.rule)}</text><text x="10" y="32" class="g-label">${escapeHtml(label)}</text><title>${escapeHtml(node.ref)}</title></g>`;
    })
    .join("");
  return `<svg class="damage-svg" data-testid="damage-graph-svg" viewBox="0 0 ${width} ${height}" width="${width}" height="${height}" role="img" aria-label="Damage graph from the root to every tainted member"><defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10 z" class="g-arrow"/></marker></defs>${edges}${nodes}</svg>`;
}

// ----- the verifier's checks -------------------------------------------------------------------

export function renderVerify(result: VerifyResult | null, canVerify: boolean, repaired: boolean, busy: boolean): string {
  const button = canVerify
    ? `<button id="run-verify" class="button button-primary" type="button" ${repaired && !busy ? "" : "disabled"}>${busy ? "Running rb-verify…" : "Run rb-verify"}</button>`
    : "";
  if (result === null || result.verdict === null) {
    return `<div data-testid="verify-panel">${button}<p class="muted">The independent verifier runs on the exported bundle after the repair. Its eight checks appear here.</p></div>`;
  }
  return `<div data-testid="verify-panel">${button}
    <p class="verdict verdict-${escapeHtml(result.verdict)}">rb-verify verdict: <strong>${escapeHtml(result.verdict)}</strong>${result.verified_at === undefined ? "" : ` · receipt verified at ledger time <time datetime="${escapeHtml(result.verified_at.ts)}">${escapeHtml(result.verified_at.ts)}</time>`}</p>
    <ol class="checks">${result.checks
      .map(
        (check) =>
          `<li class="check check-${escapeHtml(check.result)}"><span class="check-id">${escapeHtml(String(check.id ?? ""))}</span><strong>${escapeHtml(check.name ?? "")}</strong><span class="status status-check-${escapeHtml(check.result)}">${escapeHtml(check.result)}</span><span class="step-meta">${escapeHtml(check.detail)}</span></li>`,
      )
      .join("")}</ol>
    ${result.ran_on === undefined ? "" : `<p class="step-meta">${escapeHtml(result.ran_on)}</p>`}</div>`;
}

// ----- the three-way comparison ------------------------------------------------------------------

function percent(value: number | undefined): string {
  return value === undefined ? "n/a" : `${Math.round(value * 100)}%`;
}

function recordList(label: string, records: string[] | undefined, tone: string): string {
  if (records === undefined || records.length === 0) return `<p class="record-none">${escapeHtml(label)}: none</p>`;
  const shown = records.slice(0, 6).map((record) => `<code class="record record-${tone}">${escapeHtml(record)}</code>`).join("");
  return `<p class="record-label">${escapeHtml(label)}</p><div class="records">${shown}${records.length > 6 ? `<span class="muted">+${records.length - 6} more</span>` : ""}</div>`;
}

function strategyCard(result: BaselineResult): string {
  const tone = result.strategy === "rippleback" ? "green" : result.strategy === "B1" ? "red" : "amber";
  return `<article class="strategy strategy-${tone}" data-testid="strategy-${escapeHtml(result.id)}">
    <header><h3>${escapeHtml(result.label)}</h3><span class="status ${result.executed === true ? "status-executed" : ""}">${result.executed === true ? "executed" : "not executed"}</span></header>
    <div class="strategy-numbers">
      <div><span class="metric-label">Wrong records left</span><strong class="big-number">${result.wrong_count ?? 0}</strong><span class="step-meta">of ${result.damage_total ?? 0} the fault changed</span></div>
      <div><span class="metric-label">Healthy records lost</span><strong class="big-number">${result.healthy_lost_count ?? 0}</strong><span class="step-meta">of ${result.healthy_total ?? 0} untouched</span></div>
    </div>
    <p class="step-meta">damage recall ${percent(result.damage_recall)} · healthy retention ${percent(result.healthy_retention)} · ${result.steps_applied ?? 0} step(s) applied</p>
    ${recordList("Still wrong", result.wrong_records, "red")}
    ${recordList("Healthy work destroyed", result.healthy_records_lost, "amber")}
    ${result.note === undefined ? "" : `<p class="step-meta">${escapeHtml(result.note)}</p>`}
  </article>`;
}

export function renderComparison(baselines: BaselinesResponse | null): string {
  if (baselines === null) return '<p class="muted" data-testid="comparison-panel">The comparison is not loaded.</p>';
  const done = baselines.baselines.filter((result) => result.executed === true);
  if (done.length === 0) {
    const state = baselines.state ?? "waiting";
    const message =
      state === "running"
        ? "Rippleback, B1 and B2 are being executed on forks of the incident…"
        : (baselines.note ?? "The comparison runs when the repair has finished.");
    return `<p class="muted comparison-${escapeHtml(state)}" data-testid="comparison-panel">${escapeHtml(message)}</p>`;
  }
  const order = ["rippleback", "B1", "B2"];
  const sorted = [...done].sort((a, b) => order.indexOf(a.strategy ?? "") - order.indexOf(b.strategy ?? ""));
  const ranOn = done[0]?.ran_on;
  return `<div data-testid="comparison-panel"><div class="strategies">${sorted.map(strategyCard).join("")}</div>${ranOn === undefined ? "" : `<p class="step-meta">${escapeHtml(ranOn)}. Records are compared with the fault-free twin; payouts at the bank are not part of this count.</p>`}</div>`;
}
