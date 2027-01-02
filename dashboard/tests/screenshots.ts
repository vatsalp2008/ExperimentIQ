import type { Locator, Page } from "@playwright/test";
import { expect, test } from "./setup.ts";

// As wide as the dashboard gets, and sharp when a picture is opened in full size.
const WIDTH = 1152;
const MARGIN = 20;
test.use({ viewport: { width: WIDTH, height: 900 }, deviceScaleFactor: 2 });

const card = (page: Page, title: string) =>
  page.locator("section").filter({ has: page.getByRole("heading", { name: title, exact: true }) });

const file = (name: string) => `../docs/images/${name}.png`;

// From the top of the page, or of one card, to the end of another. So no card is cut off.
async function picture(page: Page, name: string, { from, to }: { from?: string; to: string }) {
  await page.mouse.move(0, 0);
  const box = async (place: Locator) => (await place.boundingBox())!;
  const scrolled = (await box(page.locator("body"))).y;
  const top = from ? (await box(card(page, from))).y - scrolled - MARGIN : 0;
  const last = await box(card(page, to));
  const end = last.y - scrolled + last.height + MARGIN;
  await page.screenshot({
    path: file(name), fullPage: true, clip: { x: 0, y: top, width: WIDTH, height: end - top },
  });
}

async function open(page: Page, panel: string) {
  await page.goto(`/#${panel}`);
  await page.waitForLoadState("networkidle"); // everything it shows has arrived
}

test("live results", async ({ page }) => {
  await open(page, "results");
  await picture(page, "live-results", { to: "Metrics" });
  await page.getByRole("button", { name: "Replay" }).click();
  await expect(page.getByText("complete")).toBeVisible();
  await picture(page, "live-results-more", { from: "Sequential testing", to: "Replay, day by day" });
});

test("diagnostics", async ({ page }) => {
  await open(page, "diagnostics");
  await picture(page, "diagnostics", { from: "Sample Ratio Mismatch", to: "Late arrivals" });
});

test("causal", async ({ page }) => {
  await open(page, "causal");
  await picture(page, "causal", { from: "Difference-in-Differences", to: "Synthetic Control" });
});

test("interference", async ({ page }) => {
  await open(page, "interference");
  await picture(page, "interference", { from: "Cluster randomization", to: "Spillover detection" });
});

test("sql explorer", async ({ page }) => {
  await open(page, "sql");
  await page.getByRole("button", { name: "Funnel by variant" }).click();
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.getByText(/^2 rows/)).toBeVisible();
  await picture(page, "sql-explorer", { from: "Query explorer", to: "Raw events or the mart?" });
});

test("builder", async ({ page }) => {
  await open(page, "builder");
  await page.getByRole("button", { name: "Calculate" }).click();
  await page.getByRole("button", { name: "Look up" }).click();
  await expect(page.getByRole("columnheader", { name: "Variant" })).toBeVisible();
  await picture(page, "builder", { from: "Experiments", to: "Import data" });
});

test("importing a file with names of its own", async ({ page, allow }) => {
  allow(/status of 404/); // results without data
  await open(page, "builder");
  await page.getByLabel("Id", { exact: true }).fill("exp_checkout_v2");
  await page.getByLabel("Name", { exact: true }).fill("Shorter checkout");
  await page.getByRole("button", { name: "Create experiment" }).click();
  const upload = card(page, "Import data");
  await expect(upload.getByText("Real events for Shorter checkout")).toBeVisible();

  // 300 visitors, who all look at two pages. A few more of the green group check out.
  const rows = Array.from({ length: 300 }, (_, i) => i).flatMap((i) => {
    const event = (name: string, minute: number, amount = "") =>
      `v${1000 + i},${name},2026-06-${10 + (i % 14)} 14:${10 + minute}:00,${i % 2 ? "green" : "blue"},${amount}`;
    return [
      event("page_view", 0), event("page_view", 3), ...(i % 3 ? [event("newsletter", 4)] : []),
      ...(i % 7 === 0 || i % 10 === 1 ? [event("checkout_done", 5, `${20 + (i % 9) * 5}.00`)] : []),
    ];
  });
  await upload.getByLabel(/^Events/).setInputFiles({
    name: "events.csv", mimeType: "text/csv",
    buffer: Buffer.from(["visitor,event,time,ab_test,amount", ...rows].join("\n")),
  });
  await upload.getByLabel("Group", { exact: true }).selectOption("ab_test");
  await upload.getByLabel("What is blue?").selectOption("control");
  await upload.getByLabel("What is checkout_done?").selectOption("purchase");
  await page.waitForLoadState("networkidle");
  await expect(upload.getByRole("button", { name: "Import data" })).toBeEnabled();
  await page.mouse.move(0, 0);
  await upload.screenshot({ path: file("import") });
});
