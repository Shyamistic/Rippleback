import { JSDOM } from "jsdom";
import { describe, expect, it } from "vitest";
import { mountConsole } from "./app";
import type {
  AgentState,
  ApprovalResponse,
  BaselineResult,
  BaselinesResponse,
  ConsoleApiLike,
  ContainmentResponse,
  GraphResponse,
  HealthResponse,
  IncidentSummary,
  JobStarted,
  PreviewResponse,
  Receipt,
  StreamMessage,
  VerifyResult,
} from "./api";
import { createRecordedRun, type RecordedRun } from "./fake-server";
import { renderComparison, renderGraphSvg, renderPhases, renderVerify, timelineRows } from "./views";

const RECORDED = createRecordedRun();

function strategy(id: string, label: string, kind: "rippleback" | "B1" | "B2", wrong: number, lost: number): BaselineResult {
  return {
    id,
    label,
    strategy: kind,
    executed: true,
    steps_applied: 7,
    wrong_count: wrong,
    healthy_lost_count: lost,
    damage_total: 8,
    healthy_total: 6,
    damage_recall: (8 - wrong) / 8,
    healthy_retention: (6 - lost) / 6,
    wrong_records: Array.from({ length: wrong }, (_, i) => `payment:PMT-INV${i + 1}`),
    healthy_records_lost: Array.from({ length: lost }, (_, i) => `ledger_entry:LE-INV${i + 4}`),
    ran_on: "simulation: three fresh in-memory Worlds replay the same scenario",
    note: "Executed.",
  };
}

const THREE: BaselinesResponse = {
  incident_id: "inc_0007",
  state: "done",
  baselines: [
    strategy("snapshot-restore", "B2: snapshot restore", "B2", 2, 3),
    strategy("rippleback", "Rippleback: damage-set repair", "rippleback", 0, 0),
    strategy("agent-only-undo", "B1: agent-only undo", "B1", 5, 0),
  ],
};

const CHECKS: VerifyResult = {
  incident_id: "inc_0007",
  verdict: "pass",
  checks: Array.from({ length: 8 }, (_, i) => ({ id: i + 1, name: `check ${i + 1}`, result: "pass", detail: "ok" })),
  verified_at: { seq: 17, ts: "2026-11-27T09:00:40Z" },
};

describe("console v1 views", () => {
  it("shows the three executed strategies side by side, Rippleback first", () => {
    const html = renderComparison(THREE);
    const dom = new JSDOM(html).window.document;
    const cards = [...dom.querySelectorAll("[data-testid^='strategy-']")].map((c) => c.getAttribute("data-testid"));
    expect(cards).toEqual(["strategy-rippleback", "strategy-agent-only-undo", "strategy-snapshot-restore"]);
    expect(dom.querySelector("[data-testid='strategy-agent-only-undo']")?.textContent).toContain("payment:PMT-INV5");
    expect(dom.querySelector("[data-testid='strategy-snapshot-restore']")?.textContent).toContain("Healthy work destroyed");
    expect(html).toContain("executed");
  });

  it("says why there is no comparison yet instead of showing an estimate", () => {
    expect(renderComparison({ incident_id: "x", baselines: [], state: "running" })).toContain("being executed");
    expect(renderComparison({ incident_id: "x", baselines: [], state: "unavailable", note: "cannot fork the ledger" })).toContain(
      "cannot fork the ledger",
    );
  });

  it("lists the verifier's eight checks and its verdict", () => {
    const dom = new JSDOM(renderVerify(CHECKS, true, true, false)).window.document;
    expect(dom.querySelectorAll(".check").length).toBe(8);
    expect(dom.querySelector(".verdict")?.textContent).toContain("pass");
    expect(dom.body.textContent).toContain("2026-11-27T09:00:40Z");
  });

  it("draws one node per damage-set member and one edge per provenance edge", () => {
    const graph = RECORDED.graph();
    const dom = new JSDOM(renderGraphSvg(graph)).window.document;
    expect(dom.querySelectorAll(".g-node").length).toBe(graph.nodes.length);
    expect(dom.querySelectorAll(".g-edge").length).toBe(graph.edges.length);
    expect(dom.querySelectorAll(".g-root").length).toBe(graph.roots.length);
  });

  it("builds the timeline from ledger events only, in sequence order", () => {
    const rows = timelineRows(RECORDED.events, null);
    expect(rows.map((r) => r.label)).toContain("Approval granted");
    const approval = RECORDED.events.find((e) => e.kind === "approval");
    expect(rows.find((r) => r.label === "Approval granted")?.ts).toBe(approval?.ts);
    expect(rows.map((r) => r.seq)).toEqual([...rows.map((r) => r.seq)].sort((a, b) => a - b));
  });

  it("marks the phase the incident is in", () => {
    const dom = new JSDOM(renderPhases("awaiting_approval")).window.document;
    expect(dom.querySelectorAll(".phase-done").length).toBe(2);
    expect(dom.querySelector(".phase-current")?.textContent).toContain("Plan ready");
  });
});

/** A live backend in miniature: each control moves the incident one phase, as the console API does. */
class LiveApi implements ConsoleApiLike {
  public calls: string[] = [];
  public incident: IncidentSummary;
  public requiresApproval = true;
  public agentState: AgentState["state"] = "running";
  public baselines: BaselinesResponse = { incident_id: "inc_0007", state: "waiting", baselines: [] };
  public constructor(private readonly run: RecordedRun) {
    this.incident = {
      ...run.summary(),
      status: "open",
      stopwatch: null,
      agent_id: "vendor-master",
      alert: {
        seq: 3,
        ts: "2026-11-27T09:00:03Z",
        summary: "alert",
        detail: "a vendor's bank account was changed",
        detector: "stand-in scanner (simulation)",
        root_candidates: ["version:v_bank1"],
      },
    };
  }
  public async listIncidents(): Promise<IncidentSummary[]> {
    return [this.incident];
  }
  public async getGraph(): Promise<GraphResponse> {
    return this.run.graph();
  }
  public async getPreview(): Promise<PreviewResponse> {
    return { ...this.run.preview(), requires_approval: this.requiresApproval, status: this.requiresApproval ? "ready" : "approved" };
  }
  public async approve(): Promise<ApprovalResponse> {
    this.calls.push("approve");
    this.requiresApproval = false;
    const approval = this.run.approve("judge");
    this.incident = { ...this.incident, status: "approved", approval };
    return approval;
  }
  public async getReceipt(): Promise<Receipt> {
    return this.run.receipt;
  }
  public async getBaselines(): Promise<BaselinesResponse> {
    return this.baselines;
  }
  public async getHealth(): Promise<HealthResponse> {
    return { backend: "simulation", note: "SIMULATION: the repair World, not the real stack.", comparison_available: true, revision: 0 };
  }
  public async getContainment(): Promise<ContainmentResponse> {
    return { backend: "simulation", agents: [{ agent_id: "vendor-master", state: this.agentState }], containment: { fences: [] } };
  }
  public async quarantine(agentId: string): Promise<unknown> {
    this.calls.push(`quarantine:${agentId}`);
    this.agentState = "quarantined";
    return {};
  }
  public async release(agentId: string): Promise<unknown> {
    this.calls.push(`release:${agentId}`);
    this.agentState = "running";
    return {};
  }
  public async contain(incidentId: string): Promise<JobStarted> {
    this.calls.push(`contain:${incidentId}`);
    this.incident = { ...this.incident, status: "awaiting_approval" };
    return { incident_id: incidentId, job_id: "job:1", status: "accepted" };
  }
  public async execute(incidentId: string): Promise<JobStarted> {
    this.calls.push(`execute:${incidentId}`);
    this.incident = { ...this.incident, status: "repaired", stopwatch: this.run.receipt.stopwatch, counts_source: "receipt" };
    this.baselines = THREE;
    return { incident_id: incidentId, job_id: "job:2", status: "accepted" };
  }
  public async verify(): Promise<VerifyResult> {
    this.calls.push("verify");
    this.incident = { ...this.incident, status: "verified" };
    return CHECKS;
  }
  public connectStream(_id: string, onMessage: (message: StreamMessage) => void): { close(): void } {
    for (const event of this.run.events) {
      onMessage({ type: "event", incident_id: "inc_0007", replay_id: "r", event });
    }
    return { close: () => undefined };
  }
}

const tick = (): Promise<void> => new Promise((resolve) => setTimeout(resolve, 5));

describe("console v1 on a live backend", () => {
  it("drives the loop from the alert to the verified receipt with the operator controls", async () => {
    const api = new LiveApi(RECORDED);
    const root = new JSDOM("<main id='app'></main>").window.document.querySelector<HTMLElement>("#app");
    if (root === null) throw new Error("test root missing");
    await mountConsole(root, api);

    expect(root.querySelector("[data-testid='backend-note']")?.textContent).toContain("Simulation.");
    expect(root.querySelector("[data-testid='alert-panel']")?.textContent).toContain("version:v_bank1");
    expect(root.querySelector("[data-testid='incident-timeline']")?.textContent).toContain("Alert raised");
    expect(root.querySelector<HTMLButtonElement>("#approve-repair")?.textContent).toContain("Approve repair");
    expect(root.querySelector<HTMLButtonElement>("#contain-incident")?.disabled).toBe(false);
    expect(root.querySelector<HTMLButtonElement>("#release-agent")?.disabled).toBe(true);
    expect(root.querySelector("[data-testid='comparison-panel']")?.textContent).toContain("when the repair has finished");

    root.querySelector<HTMLButtonElement>("#quarantine-agent")?.click();
    await tick();
    expect(api.calls).toContain("quarantine:vendor-master");
    expect(root.querySelector<HTMLButtonElement>("#release-agent")?.disabled).toBe(false);

    root.querySelector<HTMLButtonElement>("#contain-incident")?.click();
    await tick();
    expect(api.calls).toContain("contain:inc_0007");
    expect(root.querySelector<HTMLButtonElement>("#contain-incident")?.disabled).toBe(true);

    root.querySelector<HTMLButtonElement>("#approve-repair")?.click();
    await tick();
    await tick();
    expect(api.calls.slice(-2)).toEqual(["approve", "execute:inc_0007"]);
    expect(root.querySelector("[data-testid='approval-time']")?.textContent).toContain(RECORDED.approve("judge").approved_at);
    expect(root.querySelector("[data-testid='strategy-rippleback']")).not.toBeNull();
    expect(root.querySelectorAll("[data-testid^='strategy-']").length).toBe(3);

    root.querySelector<HTMLButtonElement>("#run-verify")?.click();
    await tick();
    expect(root.querySelectorAll(".check").length).toBe(8);
    expect(root.querySelector(".status-verified")?.textContent).toContain("Verified");
  });
});
