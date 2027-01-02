import { test as base, expect } from "@playwright/test";

export { expect };

// Whatever a test is about, it also fails if the page reports an error or a warning. A test
// that causes one on purpose says which: allow(/status of 404/).
export const test = base.extend<{ allow: (problem: RegExp) => void }>({
  // An open page asks for new results whenever another test has rebuilt them. If that is when
  // its own test ends, an answer that the test changes on the way would fail outside of any
  // test, and the whole run with it.
  page: async ({ page }, provide) => {
    await provide(page);
    await page.unrouteAll({ behavior: "ignoreErrors" });
  },
  allow: [async ({ page }, provide) => {
    const problems: string[] = [];
    const allowed: RegExp[] = [];
    page.on("console", (message) => {
      if (["error", "warning"].includes(message.type())) problems.push(message.text());
    });
    page.on("pageerror", (error) => problems.push(String(error)));
    await provide((problem) => { allowed.push(problem); });
    expect(problems.filter((p) => !allowed.some((a) => a.test(p)))).toEqual([]);
  }, { auto: true }],
});
