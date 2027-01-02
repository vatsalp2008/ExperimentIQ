import { appendFileSync, utimesSync, writeFileSync } from "node:fs";
import type { Page } from "@playwright/test";
import { describeImport, describeSaved, type ImportReport } from "../src/lib/importing.ts";
import { expect, test } from "./setup.ts";

const API = "http://localhost:8100";
const csv = (name: string, rows: string[]) =>
  ({ name, mimeType: "text/csv", buffer: Buffer.from(rows.join("\n")) });

// 60 users a group, with two page views each. 30 buy something in one, 20 in the other.
const USERS = Array.from({ length: 120 }, (_, i) => i);
const EVENTS = USERS.flatMap((i) => {
  const at = `6/${1 + (i % 5)}/2026 10:0${i % 10} AM,${i % 2 ? "green" : "blue"}`;
  return [`u${i},view,${at},`, `u${i},scroll,${at},`, `u${i},view,${at},`, ...(i % 4 === 0 || i % 6 === 1 ? [`u${i},checkout_done,${at},20`] : [])];
});

// The Builder with a new experiment, and its upload card.
async function open(page: Page, id: string) {
  await page.request.post(`${API}/experiments`, { data: { experiment_id: id, name: id } });
  await page.goto("/#builder");
  await page.getByRole("listitem").filter({ hasText: id }).getByRole("button", { name: id }).click();
  return page.locator("section").filter({ has: page.getByRole("heading", { name: "Import data" }) });
}

test("a file with names of its own becomes results", async ({ page, allow }) => {
  allow(/status of 404/);     // results without data
  const card = await open(page, "exp_shop");
  const submit = card.getByRole("button", { name: "Import data" });
  const file = csv("shop.csv", ["visitor,event,time,ab_bucket,amount", ...EVENTS, "u1,view,yesterday,green,"]);

  await test.step("everything that is unclear is asked at once", async () => {
    await expect(submit).toBeDisabled();
    await card.getByLabel(/^Events/).setInputFiles(file);
    await expect(card.getByText("Who is in which group?")).toBeVisible();
    await expect(card.getByText("Does '6/1/2026 10:00 AM' start with the day or with the month?")).toBeVisible();
    await expect(card.getByText("1 row with a time that can't be read (row 411: 'yesterday').")).toBeVisible();
    await expect(submit).toBeDisabled();
  });

  await test.step("and can be answered", async () => {
    await expect(card.getByLabel("User", { exact: true })).toHaveValue("visitor");
    await card.getByLabel("Group", { exact: true }).selectOption("ab_bucket");
    await card.getByLabel("What is blue?").selectOption("control");
    await expect(card.getByLabel("What is green?")).toHaveValue("treatment");     // what else
    await card.getByRole("combobox", { name: "Dates" }).selectOption("start with the month");
    await expect(card.getByText("240 events of 60 users in control and 60 in treatment")).toBeVisible();
    await expect(submit).toBeDisabled();
    await card.getByLabel("What is checkout_done?").selectOption("purchase");
    await card.getByLabel("Leave these rows out").check();
    await expect(card.getByText("290 events of 60 users in control and 60 in treatment")).toBeVisible();
    await expect(card.getByLabel("First day of the experiment")).toHaveValue("2026-06-01");
  });

  await test.step("other days change what counts", async () => {
    await card.getByLabel("Last day").fill("2026-06-02");
    await expect(submit).toBeEnabled();         // not before the field is left
    await card.getByLabel("Last day").blur();
    await expect(card.getByText("116 events of 24 users in control and 24 in treatment")).toBeVisible();
    await card.getByLabel("Last day").fill("2026-06-05");
    await card.getByLabel("Last day").blur();
    await expect(card.getByText("290 events of 60 users")).toBeVisible();
  });

  await test.step("import it", async () => {
    await submit.click();
    await expect(card.getByText("Imported 290 events and 120 new users.")).toBeVisible();
    await expect(submit).toBeDisabled();        // ready for the next file
    await expect(page.getByRole("listitem").filter({ hasText: "exp_shop" })).toContainText("120 users");
    await card.getByRole("link", { name: "See the results" }).click();
    await expect(page.getByText("N = 60 / 60")).toBeVisible();
    await expect(page.getByText(/^No data for: .*Error rate, Load time/)).toBeVisible();
  });

  await test.step("the lookup knows where the group comes from", async () => {
    await page.getByRole("link", { name: "Builder", exact: true }).click();
    await page.getByLabel("User id").fill("u1");
    await page.getByRole("button", { name: "Look up" }).click();
    await expect(page.getByRole("row").filter({ hasText: "exp_shop" })).toContainText("imported from a file");
  });
});

test("groups can be in a file of their own, and more events can follow", async ({ page, allow }) => {
  allow(/status of (404|422)/);     // results without data, and a file that can't be read
  const card = await open(page, "exp_two_files");
  const submit = card.getByRole("button", { name: "Import data" });
  const rows = USERS.map((i) => `t${i},click,2026-06-0${1 + (i % 5)} 10:00:00`);

  await card.getByLabel(/^Events/).setInputFiles(csv("broken.parquet", rows));
  await expect(card.getByText("'broken.parquet' can't be read")).toBeVisible();
  await card.getByLabel(/^Events/).setInputFiles(csv("events.csv", ["who,action,time", ...rows]));
  await card.getByLabel("User", { exact: true }).selectOption("who");
  await expect(card.getByText("Who is in which group?")).toBeVisible();
  await card.getByLabel(/^Groups/).setInputFiles(csv("groups.csv", ["who,arm", ...USERS.map((i) => `t${i},${"AB"[i % 2]}`)]));
  await expect(card.getByText("Which column of 'groups.csv' is the user?")).toBeVisible();
  // What was said about the first file still counts.
  await card.locator("details").filter({ hasText: "Columns of the groups" }).getByLabel("User").selectOption("who");
  await submit.click();
  await expect(card.getByText("Imported 120 events and 120 new users.")).toBeVisible();

  await test.step("the same events again, and one more", async () => {
    await card.getByLabel(/^Events/).setInputFiles(
      csv("events.csv", ["user,action,time", ...rows, "t1,click,2026-06-06 10:00:00"]));
    await expect(card.getByText("The experiment already has data of 120 users. Add to it, or replace it?")).toBeVisible();
    await card.getByRole("combobox", { name: "Current data" }).selectOption("Keep it, and add this");
    await submit.click();
    await expect(card.getByText("Imported 1 event and 0 new users. 120 events had been imported before.")).toBeVisible();
  });
});

test("a file that changes after it was chosen", async ({ page, allow }, testInfo) => {
  allow(/status of 404|ERR_UPLOAD_FILE_CHANGED/);
  const card = await open(page, "exp_changed");
  const file = testInfo.outputPath("events.csv");
  writeFileSync(file, "user,event,time,group\na,view,2026-06-01,A\nb,view,2026-06-01,B\n");
  await card.getByLabel(/^Events/).setInputFiles(file);
  await expect(card.getByText("2 events of 1 user in control and 1 in treatment")).toBeVisible();
  appendFileSync(file, "c,view,2026-06-01,B\n");
  utimesSync(file, Date.now() / 1000, Date.now() / 1000 + 5);     // the browser compares whole seconds
  await card.getByRole("button", { name: "Import data" }).click();
  await expect(card.getByText("The file could not be sent. Choose it again: it may have changed.")).toBeVisible();
  await card.getByLabel(/^Events/).setInputFiles(file);
  await expect(card.getByText("3 events of 1 user in control and 2 in treatment")).toBeVisible();
});

test("what was imported is said in words", () => {
  const nothing = { n_events: 0 } as ImportReport;
  expect(describeImport(nothing)).toBe("");
  expect(describeImport({
    ...nothing, n_events: 1234, n_control: 1, n_treatment: 2000,
    first_event: "2026-06-01T10:00:00", last_event: "2026-06-03T10:00:00",
  })).toBe("1,234 events of 1 user in control and 2,000 in treatment, 2026‑06‑01 to 2026‑06‑03.");
  expect(describeSaved({ n_events: 1, n_known_events: 0, n_users: 2000 })).toBe("Imported 1 event and 2,000 new users.");
});
