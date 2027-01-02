import type { APIRequestContext, Page } from "@playwright/test";
import { expect, test } from "./setup.ts";

const API = "http://localhost:8100";

// Cuts the page off from the API, and connects it again.
async function cable(page: Page) {
  let plugged = true;
  const sockets: { close: () => Promise<void> }[] = [];
  await page.route(`${API}/**`, (route) => (plugged ? route.continue() : route.abort()));
  await page.routeWebSocket(/\/ws\/updates$/, (socket) => {
    if (!plugged) return socket.close();
    socket.connectToServer();
    sockets.push(socket);
  });
  return {
    unplug: async () => { plugged = false; await Promise.all(sockets.splice(0).map((s) => s.close())); },
    plugIn: () => { plugged = true; },
  };
}

const fill = async (request: APIRequestContext, id: string, scenario: string, replace = false) => {
  const answer = await request.post(`${API}/experiments/${id}/data`, {
    data: { scenario, n_users: 1000, n_days: 7, replace },
  });
  expect(answer.status(), await answer.text()).toBe(201);
};

test("results of a build that another program started appear by themselves", async ({ page, request, allow }) => {
  allow(/status of 404/);       // there are no results at first
  let loads = 0;
  page.on("load", () => { loads += 1; });
  const id = "filled_from_elsewhere";
  await request.post(`${API}/experiments`, { data: { experiment_id: id, name: "From elsewhere" } });
  await page.goto("/#results");
  await page.getByRole("combobox").first().selectOption(id);
  await expect(page.getByRole("heading", { name: "Metrics" })).toHaveCount(0);

  await fill(request, id, "winner");
  await expect(page.getByRole("heading", { name: "Metrics" })).toBeVisible();
  const age = Date.now() - Date.parse((await page.getByRole("time").getAttribute("datetime"))!);
  expect(age).toBeLessThan(30_000);

  await page.getByRole("link", { name: "Causal" }).click();
  await expect(page.getByRole("heading", { name: "Propensity Score Matching" })).toBeVisible();
  const before = await page.getByRole("main").innerText();
  await fill(request, id, "harmful", true);
  await expect(page.getByRole("main")).not.toHaveText(before, { useInnerText: true });
  await expect(page.getByRole("heading", { name: "Propensity Score Matching" })).toBeVisible();
  expect(loads).toBe(1);
});

test("without the API, the page says how to start it, and then goes on", async ({ page, allow }) => {
  allow(/ERR_FAILED/);
  const { unplug, plugIn } = await cable(page);
  await unplug();
  await page.goto("/");
  await expect(page.getByText("is the API running on :8000?")).toBeVisible();
  await expect(page.getByText("API not reachable")).toBeVisible();
  plugIn();
  await expect(page.getByText("warehouse ready")).toBeVisible();
  await expect(page.getByText("is the API running on :8000?")).toHaveCount(0);
  await expect(page.getByLabel("Primary metric").getByRole("option")).not.toHaveCount(0);   // from the API
});

test("an interruption changes nothing on the screen", async ({ page, allow }) => {
  allow(/ERR_FAILED/);
  const { unplug, plugIn } = await cable(page);
  await page.goto("/#results");
  const verdict = page.getByRole("heading", { name: "Keep running" });
  await expect(verdict).toBeVisible();
  await expect(page.getByText(/^Results from /)).toBeVisible();
  await unplug();
  await expect(page.getByText("API not reachable")).toBeVisible();
  await expect(page.getByText(/^Results from /)).toHaveCount(0);        // nobody knows
  await expect(verdict).toBeVisible();
  plugIn();
  await expect(page.getByText("warehouse ready")).toBeVisible();
  await expect(page.getByText(/^Results from /)).toBeVisible();
  await expect(verdict).toBeVisible();
});

test("the API starts with an empty warehouse, and later there is a first build", async ({ page, allow }) => {
  allow(/ERR_FAILED/);
  let up = false;
  let tell = (_: string) => {};
  await page.route(`${API}/**`, (route) => (up ? route.continue() : route.abort()));
  await page.route(`${API}/health`, (route) => (up
    ? route.fulfill({ json: { status: "ok", warehouse_ready: false, built_at: null } }) : route.abort()));
  await page.routeWebSocket(/\/ws\/updates$/, (socket) => {
    if (!up) return socket.close();
    tell = (built_at) => socket.send(JSON.stringify({ built_at }));
  });
  await page.goto("/");
  await expect(page.getByText("is the API running on :8000?")).toBeVisible();
  up = true;
  await expect(page.getByText("warehouse not built")).toBeVisible();
  await expect(page.getByRole("heading", { name: "New experiment" })).toBeVisible();
  tell("2026-06-21T14:03:22.518204Z");
  await expect(page.getByText("warehouse ready")).toBeVisible();
  await expect(page.getByText("Results from Jun 21, 2:03:22 PM")).toBeVisible();
});
