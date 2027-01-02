import { defineConfig } from "@playwright/test";
import tests from "./playwright.config.ts";

// Takes the pictures for the README (make screenshots), of the demo with all its users.
const [api, dashboard] = [tests.webServer!].flat();

export default defineConfig({
  ...tests,
  testMatch: "screenshots.ts",
  workers: 1, // one after the other: some show times, and the last one changes the data
  webServer: [{ ...api, command: api.command.replace(/\d+$/, "20000") }, dashboard],
});
