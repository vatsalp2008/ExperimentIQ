import type { Page } from "@playwright/test";
import { expect, test } from "./setup.ts";

// The part of the API's answer that these tests change.
interface Results {
  metrics: {
    name: string; label: string; role: string;
    baseline: number; relative_change: number | null; test: { effect_size: number | null };
  }[];
  without_data: string[];
  novelty: object;
}

// Changes the demo's results on their way to the page.
async function change(page: Page, edit: (results: Results) => void) {
  await page.route("**/results/exp_001", async (route) => {
    const response = await route.fetch();
    const results: Results = await response.json();
    edit(results);
    await route.fulfill({ response, json: results });
  });
}

const rowOf = (page: Page, metric: string) =>
  page.getByRole("table").first().getByRole("row").filter({ hasText: metric });

test("metrics show their unit, and which way is good", async ({ page }) => {
  await page.goto("/#results");
  const p95 = rowOf(page, "Load time (p95)");
  await expect(p95).toContainText("percentile of all page loads");
  await expect(p95).toContainText("lower is better");
  await expect(p95).toContainText(/\d,\d{3} ms/);
  await expect(rowOf(page, "Session duration")).toContainText(/\d{3}\.\d s/);
  await expect(rowOf(page, "Error rate")).toContainText("lower is better");
  await expect(rowOf(page, "Revenue per user")).not.toContainText("lower is better");
});

test("with a primary metric in milliseconds, the charts say so", async ({ page }) => {
  await change(page, (results) => {
    const p95 = results.metrics.find((m) => m.name === "load_time_p95")!;
    results.metrics = [{ ...p95, role: "primary" }, ...results.metrics.filter((m) => m !== p95)];
    Object.assign(results.novelty, { effect_by_week: [-181, -95, -90], stabilised_effect: -92.5 });
  });
  await page.goto("/#results");
  await expect(page.getByText("the change in load time (p95) in ms with its 95% interval")).toBeVisible();
  await page.getByRole("link", { name: "Diagnostics" }).click();
  await expect(page.getByText("Effect on load time (p95) in ms, week by week.")).toBeVisible();
  await expect(page.locator("section").filter({ hasText: "Novelty effect" }).getByText("−93")).toBeVisible();
});

test("what wasn't measured is named, not shown as zero", async ({ page }) => {
  await change(page, (results) => {
    const missing = results.metrics.filter((m) => ["error_rate", "conversion_rate"].includes(m.name));
    results.metrics = results.metrics.filter((m) => !missing.includes(m));
    results.without_data = missing.map((m) => m.label);
  });
  await page.goto("/#results");
  await expect(page.getByText("No data for: Error rate, Conversion rate.")).toBeVisible();
  await expect(rowOf(page, "Error rate")).toHaveCount(0);
  await expect(page.getByText("Nobody has bought anything yet.")).toBeVisible();
});

test("a change from zero has no percentage", async ({ page }) => {
  await change(page, ({ metrics: [primary] }) => {
    Object.assign(primary, { baseline: 0, relative_change: null });
    primary.test.effect_size = null;
  });
  await page.goto("/#results");
  await expect(rowOf(page, "Purchase rate")).toContainText("—");
  await expect(rowOf(page, "Purchase rate")).not.toContainText(/%|NaN|Infinity/);
});
