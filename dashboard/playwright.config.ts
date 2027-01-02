import { existsSync } from "node:fs";
import { defineConfig } from "@playwright/test";

// Operates the built dashboard in a real browser. Both servers have ports of their own,
// and the API has a warehouse of its own, so this can run next to the real ones.
const API = "http://localhost:8100";
const DASHBOARD = "http://localhost:4180";
const BUILD = "node_modules/.tmp/dashboard";

const VENV = "../.venv/bin/python";
const PYTHON = process.env.EXPERIMENTIQ_PYTHON ?? (existsSync(VENV) ? VENV : "python");

export default defineConfig({
  testDir: "tests",
  fullyParallel: true,
  workers: 4,
  forbidOnly: !!process.env.CI,
  timeout: 60_000,
  // One test makes the API rebuild its tables, and the requests of the others wait for it.
  expect: { timeout: 30_000 },
  reporter: "list",
  use: {
    baseURL: DASHBOARD,
    viewport: { width: 1280, height: 900 },
    locale: "en-US",
    timezoneId: "UTC",
    trace: "retain-on-failure",
  },
  webServer: [
    {
      command: `"${PYTHON}" tests/backend.py 8100 6000`,
      url: `${API}/health`,
      timeout: 120_000,
      gracefulShutdown: { signal: "SIGTERM", timeout: 5_000 },
    },
    {
      command: `npx vite build --outDir ${BUILD} --logLevel error && npx vite preview --outDir ${BUILD} --port 4180 --strictPort`,
      url: DASHBOARD,
      env: { VITE_API_BASE: API },
    },
  ],
});
