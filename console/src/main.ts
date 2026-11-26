// Console stub (W00). The views themselves are W15 and W21.
//
// Order of the views, from section 3.14 of the plan: network swimlanes, incident stopwatch, damage
// graph, repair preview and approval, baseline comparison, receipt and verifier, boundary panel,
// health panel. Every one of them reads from the gateway's event stream or REST endpoints; none of
// them computes a number of its own, because the ledger is authoritative and the console must not
// be able to disagree with it.

const VIEWS = [
  "swimlanes",
  "stopwatch",
  "damage-graph",
  "repair-preview",
  "baseline-comparison",
  "receipt-and-verifier",
  "boundary",
  "health",
] as const;

export type ViewId = (typeof VIEWS)[number];

export function mount(root: HTMLElement): void {
  const list = VIEWS.map((view) => `<li data-view="${view}">${view}</li>`).join("");
  root.innerHTML = `<h1>Rippleback console</h1><p>W00 stub. Views land in W15 and W21.</p><ul>${list}</ul>`;
}

const app = document.getElementById("app");
if (app) {
  mount(app);
}
