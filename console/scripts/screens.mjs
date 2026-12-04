// Screenshots of each step of the loop, for the deck and the video (docs/finale/screens).
//
//   node scripts/screens.mjs
//
// It drives a running console API (python -m rippleback.console_api, serving console/dist) with a
// headless Edge or Chrome: alert, quarantine, release refused, fence and plan, approval and repair,
// the three-way comparison, and the verified receipt. Whatever the backend is (simulation or the real
// stack), the console's own banner says so in every image.
import { mkdirSync } from "node:fs";
import { resolve } from "node:path";
import { chromium } from "playwright-core";

const base = process.env.CONSOLE_URL ?? "http://127.0.0.1:18630";
const out = resolve(process.env.SCREENS_DIR ?? "../docs/finale/screens");
const browserPath =
  process.env.BROWSER ?? "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
mkdirSync(out, { recursive: true });

const browser = await chromium.launch({ executablePath: browserPath, headless: true });
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 }, deviceScaleFactor: 1 });
const shot = async (name, selector) => {
  const path = resolve(out, `${name}.png`);
  if (selector === undefined) await page.screenshot({ path, fullPage: true });
  else await page.locator(selector).first().screenshot({ path });
  console.log(`saved ${path}`);
};
const status = (text) => page.waitForFunction((t) => document.querySelector(".header-status .status")?.textContent?.includes(t), text, { timeout: 30000 });

try {
  await page.goto(base);
  await page.waitForSelector("[data-testid=alert-panel]", { timeout: 30000 });
  await page.waitForFunction(() => document.querySelector(".stream-status")?.textContent?.includes("Live"), null, { timeout: 30000 });
  await shot("01-alert-and-root");

  await page.click("#quarantine-agent");
  await page.waitForFunction(() => !document.querySelector("#release-agent")?.disabled, null, { timeout: 15000 });
  await shot("02-agent-quarantined");

  await page.click("#contain-incident");
  await status("Approval required");
  await page.click("#release-agent");
  await page.waitForSelector(".error-banner", { timeout: 15000 });
  await shot("03-fence-installed-release-refused");

  await page.click("#approve-repair");
  await status("Repaired");
  await shot("04-approved-and-repaired");

  await page.waitForSelector("[data-testid=strategy-snapshot-restore]", { timeout: 15000 });
  await shot("05-three-way-comparison");
  await shot("05b-three-way-comparison-panel", "[data-testid=comparison-panel]");

  await page.click("#run-verify");
  await page.waitForFunction(() => document.querySelectorAll(".check").length === 8, null, { timeout: 60000 });
  await status("Verified");
  await shot("06-receipt-and-eight-checks");
  await shot("06b-verifier-checks-panel", "[data-testid=verify-panel]");
  await shot("07-damage-graph", "[data-testid=damage-graph-svg]");
} finally {
  await browser.close();
}
