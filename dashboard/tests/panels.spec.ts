import { expect, test } from "./setup.ts";

// What every panel has to show for the demo experiment.
const PANELS = [
  { id: "builder", charts: 0, cards: ["Experiments", "Power / sample size", "Assignment lookup", "New experiment", "Generate data"] },
  { id: "results", charts: 1, cards: ["Metrics", "Sequential testing", "CUPED variance reduction", "Enough users?", "Frequentist vs Bayesian", "Replay, day by day"] },
  { id: "diagnostics", charts: 3, cards: ["Sample Ratio Mismatch", "Novelty effect", "Assignment balance over time", "Late arrivals"] },
  { id: "causal", charts: 4, cards: ["Difference-in-Differences", "Propensity Score Matching", "Synthetic Control"] },
  { id: "interference", charts: 1, cards: ["Cluster randomization", "Spillover detection"] },
  { id: "sql", charts: 0, cards: ["Query explorer", "Raw events or the mart?"] },
];

const DRAWN = /^M[^N]+$/;     // a path, and no "NaN" in it

for (const { id, charts, cards } of PANELS) {
  test(`the ${id} panel shows all of its cards and charts`, async ({ page }) => {
    await page.goto(`/#${id}`);
    for (const title of cards) {
      await expect(page.getByRole("heading", { name: title, exact: true })).toBeVisible();
    }
    const drawn = page.locator(".recharts-wrapper");
    await expect(drawn).toHaveCount(charts);
    for (const chart of await drawn.all()) {
      const series = chart.locator(".recharts-line, .recharts-area, .recharts-bar, .recharts-scatter");
      await expect(series).not.toHaveCount(0);
      for (const one of await series.all()) {
        const marks = one.locator(".recharts-curve, .recharts-rectangle, .recharts-symbols");
        await expect(marks.first()).toHaveAttribute("d", DRAWN);
      }
    }
    await expect(page.getByRole("main")).not.toContainText(/NaN|undefined|null|Infinity|navailable|…$/);
  });
}

test("the verdict comes with a reason for every check", async ({ page }) => {
  await page.goto("/#results");
  await expect(page.getByRole("heading", { name: "Keep running" })).toBeVisible();
  for (const check of ["Traffic split.", "Primary metric.", "Guardrails.", "Enough users.", "Novelty."]) {
    await expect(page.getByRole("listitem").filter({ hasText: check })).toHaveText(/\. .{10}/);
  }
});

test("every metric of the catalog has its row, and CUPED can be compared", async ({ page, request }) => {
  const catalog: { label: string }[] = await (await request.get("http://localhost:8100/meta/metrics")).json();
  await page.goto("/#results");
  const table = page.getByRole("table").first();
  for (const { label } of catalog) {
    await expect(table.getByRole("row").filter({ hasText: label })).toHaveCount(1);
  }
  const without = table.getByText("without CUPED");
  await expect(without).toHaveCount(0);
  await page.getByLabel("Show the results without CUPED alongside").check();
  await expect(without).toHaveCount(2);       // revenue and conversion rate
});

test("the replay streams every day of the experiment", async ({ page }) => {
  await page.goto("/#results");
  await page.getByRole("button", { name: "Replay" }).click();
  const card = page.locator("section").filter({ hasText: "Replay, day by day" });
  await expect(card.getByText("complete")).toBeVisible();
  await expect(card.locator(".recharts-xAxis-tick-labels")).toContainText("192021");   // the last days
  await expect(card.locator(".recharts-line-curve")).toHaveAttribute("d", DRAWN);
});

test("matching finds the known effect, and says how sure it is", async ({ page }) => {
  await page.goto("/#causal");
  const card = page.locator("section").filter({ hasText: "Propensity Score Matching" });
  await expect(card).toContainText("True effect+8.0");
  await expect(card).toContainText(/Users vs others\+9\.\d\d/);
  await expect(card).toContainText("PSM estimate+8.0895% CI [7.8, 8.3]");
});

test("the cluster example shows which test gets it wrong", async ({ page }) => {
  await page.goto("/#interference");
  const verdictOf = (method: string) => page.locator("div.border").filter({ hasText: method });
  await expect(verdictOf("Naive (individual-level)")).toContainText("p = 9.90e-10×false positive");
  await expect(verdictOf("Cluster-level (correct)")).toContainText("p = 0.129✓not significant");
});

test("the browser tab shows the project's name and icon", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveTitle("ExperimentIQ");
  // A missing file is no error: the server sends the page instead.
  const icon = await page.request.get((await page.locator("link[rel=icon]").getAttribute("href"))!);
  expect(icon.headers()["content-type"]).toBe("image/svg+xml");
});

test("a link opens the panel it names", async ({ page }) => {
  await page.goto("/");
  for (const name of ["Diagnostics", "SQL Explorer", "Builder"]) {
    await page.getByRole("link", { name, exact: true }).click();
    await expect(page.locator("nav [aria-current=page]")).toHaveText(name);
  }
});
