import { expect, test } from "./setup.ts";

test("an experiment goes from an idea to a verdict", async ({ page, allow }) => {
  allow(/status of 40[49]/);     // results without data, and an id that is taken
  await page.goto("/#builder");
  const list = page.locator("section").filter({ has: page.getByRole("heading", { name: "Experiments", exact: true }) });
  const entry = list.getByRole("listitem").filter({ hasText: "exp_shorter" });
  const create = page.getByRole("button", { name: "Create experiment" });

  await test.step("create it", async () => {
    await expect(create).toBeDisabled();       // it needs an id and a name
    await page.getByLabel("Id", { exact: true }).fill("exp_shorter");
    await page.getByLabel("Name").fill("Shorter checkout");
    await page.getByRole("checkbox", { name: "Click-through rate" }).check();
    await create.click();
    await expect(page.getByText("Created exp_shorter. Generate or import its data below.")).toBeVisible();
    await expect(entry).toContainText("draft");
    await expect(entry).toContainText("no data yet");
  });

  await test.step("the same id can't be used twice", async () => {
    await page.getByLabel("Id", { exact: true }).fill("exp_shorter");
    await page.getByLabel("Name").fill("Another one");
    await create.click();
    await expect(page.getByText("experiment_id already exists")).toBeVisible();
  });

  await test.step("without data, its results point to the Builder", async () => {
    await page.getByRole("link", { name: "Live Results" }).click();
    await expect(page.getByText("Shorter checkout has no data yet.")).toBeVisible();
    await page.getByRole("link", { name: "Import or generate some in the Builder" }).click();
  });

  await test.step("generate data", async () => {
    await page.getByLabel("What the change does to users").selectOption("Guardrail breach");
    await expect(page.getByText("the right verdict is")).toContainText("Do not ship");
    await page.getByRole("spinbutton", { name: /^Users/ }).fill("5000");
    await page.getByRole("button", { name: "Generate data" }).click();
    await expect(page.getByText(/^Loaded [\d,]+ events from 5,000 users\./)).toBeVisible();
    await expect(entry).toContainText("running");
    await expect(entry).toContainText("5,000 users");
  });

  await test.step("read the verdict", async () => {
    await page.getByRole("link", { name: "See the results" }).click();
    await expect(page.getByRole("heading", { name: "Do not ship" })).toBeVisible();
    await expect(page.getByText("Click-through rate got significantly worse")).toBeVisible();
  });

  await test.step("stop it", async () => {
    await page.getByRole("link", { name: "Builder", exact: true }).click();
    await entry.getByRole("button", { name: "stop" }).click();
    await expect(entry).toContainText("stopped");
    await expect(entry).toContainText("v3");     // created, started, stopped
  });
});

test("the power calculator answers", async ({ page }) => {
  await page.goto("/#builder");
  await page.getByRole("button", { name: "Calculate" }).click();
  // 5% against 6%, at 5% significance and 80% power
  const card = page.locator("section").filter({ hasText: "Power / sample size" });
  await expect(card).toContainText("N / variant8,158");
  await expect(card).toContainText("Total N16,316");
});

test("a user can be looked up, whether assigned or not", async ({ page }) => {
  await page.goto("/#builder");
  const demo = page.getByRole("row").filter({ hasText: "exp_001" });
  await page.getByRole("button", { name: "Look up" }).click();
  await expect(demo).toContainText(/control|treatment/);
  await expect(demo).toContainText("2026-06-01");
  await page.getByLabel("User id").fill("somebody new");
  await page.getByRole("button", { name: "Look up" }).click();
  await expect(demo).toContainText("not yet");
});
