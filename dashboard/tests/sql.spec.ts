import { expect, test } from "./setup.ts";

test.beforeEach(({ page }) => page.goto("/#sql"));

test("the editor is locked until its query knows the experiment", async ({ page }) => {
  let arrive = () => {};
  const arrived = new Promise<void>((resolve) => { arrive = resolve; });
  await page.route("**/experiments", async (route) => {
    await arrived;
    await route.continue();
  });
  await page.reload();
  const editor = page.getByLabel("SQL query");
  await expect(editor).toHaveValue(/experiment_id = ''/);
  await expect(editor).not.toBeEditable();
  arrive();
  await expect(editor).toHaveValue(/experiment_id = '\w+'/);
  await expect(editor).toBeEditable();
});

test("every ready-made query runs and can be explained", async ({ page }) => {
  const queries = page.getByRole("heading", { name: "Query explorer" }).locator("../..").getByRole("button")
    .filter({ hasNotText: /^(Run|Explain)$/ });
  await expect(queries).not.toHaveCount(0);
  for (const query of await queries.all()) {
    await query.click();
    await page.getByRole("button", { name: "Run", exact: true }).click();
    await expect(page.getByText(/^\d+ rows · \d+ ms$/)).toBeVisible();
    await page.getByRole("button", { name: "Explain", exact: true }).click();
    await expect(page.getByRole("heading", { name: "Query plan" })).toBeVisible();
    await expect(page.getByRole("row").filter({ hasText: "scan" }).first()).toBeVisible();
  }
});

test("the daily query returns a row per day and group", async ({ page }) => {
  await page.getByRole("button", { name: "Daily conversion by variant" }).click();
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.getByText(/^42 rows/)).toBeVisible();
  await expect(page.getByRole("row").nth(1)).toContainText(/2026-06-01.*control.*0\.\d+/);
});

test("the funnel shows how many users took each step", async ({ page }) => {
  await page.getByRole("button", { name: "Funnel by variant" }).click();
  const query = page.getByLabel("SQL query");
  const lines = (await query.inputValue()).split("\n").length;
  await expect(query).toHaveJSProperty("rows", lines);         // all of it can be seen
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.getByText(/^2 rows/)).toBeVisible();
  const headers = await page.getByRole("columnheader").allTextContents();
  const cells = await page.getByRole("row").nth(1).getByRole("cell").allTextContents();
  const value = (column: string) => Number(cells[headers.indexOf(column)]);
  const steps = ["users", "viewed", "clicked", "added_to_cart", "bought"].map(value);
  expect(steps).toEqual([...steps].sort((a, b) => b - a));
  expect(value("bought")).toBeGreaterThan(0);
  expect(value("view_to_click")).toBeCloseTo(value("clicked") / value("viewed"), 3);
  expect(value("click_to_cart")).toBeCloseTo(value("added_to_cart") / value("clicked"), 3);
  expect(value("cart_to_purchase")).toBeCloseTo(value("bought") / value("added_to_cart"), 3);
});

test("mistakes and forbidden statements are explained", async ({ page, allow }) => {
  allow(/status of 4(00|22)/);     // a mistake, and a forbidden statement
  const ask = async (sql: string) => {
    await page.getByLabel("SQL query").fill(sql);
    await page.getByRole("button", { name: "Run", exact: true }).click();
  };
  await ask("select * from nowhere");
  await expect(page.getByRole("alert")).toContainText("nowhere does not exist");
  await ask("drop table raw.events");
  await expect(page.getByRole("alert")).toContainText("read-only");
});

test("the benchmark compares both ways and opens its queries", async ({ page }) => {
  await expect(page.getByText(/^[\d.]+× faster$/)).toBeVisible();
  await page.getByRole("button", { name: "Open query" }).first().click();
  await expect(page.getByLabel("SQL query")).toHaveValue(/raw\.events/);
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.getByText(/rows.* · \d+ ms$/)).toBeVisible();
});
