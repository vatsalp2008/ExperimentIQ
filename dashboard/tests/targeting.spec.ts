import { describeReasons, describeRules, toTargeting } from "../src/lib/targeting.ts";
import { expect, test } from "./setup.ts";

test("an experiment can be limited to some users", async ({ page, allow }) => {
  allow(/status of (404|422)/);     // results without data, and a country that doesn't exist
  await page.goto("/#builder");
  const entry = page.getByRole("listitem").filter({ hasText: "exp_abroad" });
  const create = page.getByRole("button", { name: "Create experiment" });

  await test.step("a mistake in the rules is explained", async () => {
    await page.getByLabel("Id", { exact: true }).fill("exp_abroad");
    await page.getByLabel("Name").fill("Welcome page abroad");
    await page.getByLabel("Countries").fill("Japan");
    await page.getByLabel("Account age, at most (days)").fill("0");
    await page.getByRole("checkbox", { name: "mobile" }).check();
    await page.getByRole("checkbox", { name: "tablet" }).check();
    await create.click();
    await expect(page.getByText("'Japan' is no country code; use two letters, such as US")).toBeVisible();
  });

  await test.step("the rules are shown with the experiment", async () => {
    await page.getByLabel("Countries").fill("jp, ng");
    await create.click();
    await expect(entry).toContainText("Only JP, NG · mobile, tablet · new users");
    await expect(page.getByLabel("Countries")).toHaveValue("");      // ready for the next one
    await expect(page.getByRole("checkbox", { name: "mobile" })).not.toBeChecked();
    await expect(page.getByRole("listitem").filter({ hasText: "exp_001" })).not.toContainText("Only");
  });

  await test.step("the lookup says who could take part", async () => {
    await entry.getByRole("button", { name: "start" }).click();
    await expect(entry).toContainText("running");
    const row = page.getByRole("row").filter({ hasText: "exp_abroad" });
    await page.getByRole("button", { name: "Look up" }).click();     // a user of the demo
    await expect(row).toContainText("not eligible");
    await expect(row).toContainText(/country: (US|GB|CA|DE|FR|IN|BR|AU)/);
    await expect(page.getByRole("row").filter({ hasText: "exp_001" })).toContainText("open to everybody");
    await page.getByLabel("User id").fill("somebody new");
    await page.getByRole("button", { name: "Look up" }).click();
    await expect(row).toContainText(/(control|treatment) if eligible/);
    await expect(row).toContainText("country: unknown, device: unknown, account age in days: unknown");
  });
});

test("empty fields are no limit, and zero days is one", () => {
  const everybody = { countries: null, devices: null, max_account_age_days: null };
  expect(toTargeting({ countries: " ", devices: [], days: "" })).toEqual(everybody);
  expect(toTargeting({ countries: "US;ca  de", devices: ["mobile"], days: "0" })).toEqual(
    { countries: ["US", "ca", "de"], devices: ["mobile"], max_account_age_days: 0 });
  expect(describeRules(everybody)).toBe("");
  expect(describeRules({ ...everybody, max_account_age_days: 30 })).toBe("Only accounts up to 30 days old");
  expect(describeReasons({ country: "US", account_age_days: 0 })).toBe("country: US, account age in days: 0");
});
