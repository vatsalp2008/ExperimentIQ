import { expect, test } from "@playwright/test";
import { fixed, formatP, formatTinyP, rounded, signed, ticksFor, valueAxis } from "../src/lib/theme.ts";

// The helpers that decide how numbers and axes look. No browser needed.

test("ticks are round numbers that cover the data", () => {
  expect(ticksFor(0, 100)).toEqual([0, 20, 40, 60, 80, 100]);
  expect(ticksFor(-3, 11)).toEqual([-5, 0, 5, 10, 15]);
  for (const lo of [-7.3e5, -42, -1, -0.0013, 0, 2.9e-6, 0.07, 3, 99.9, 8.1e4]) {
    for (const width of [1.7e-4, 0.01, 0.35, 1, 4.9, 60, 777, 5e6]) {
      const ticks = ticksFor(lo, lo + width);
      const slack = (ticks[1] - ticks[0]) * 1e-6;     // rounding noise
      const range = `${lo} to ${lo + width}: ${ticks}`;
      expect(ticks[0], range).toBeLessThanOrEqual(lo + slack);
      expect(ticks.at(-1), range).toBeGreaterThanOrEqual(lo + width - slack);
      expect(ticks.length, range).toBeGreaterThanOrEqual(3);
      expect(ticks.length, range).toBeLessThanOrEqual(7);
    }
  }
});

test("a range without width still gets an axis", () => {
  expect(ticksFor(5, 5).length).toBeGreaterThanOrEqual(1);
  expect(valueAxis([0, 0]).domain.every(Number.isFinite)).toBe(true);
});

test("an axis includes zero unless told otherwise", () => {
  expect(valueAxis([52, 61]).domain[0]).toBe(0);
  expect(valueAxis([52, 61], { zero: false }).domain[0]).toBe(52);
});

test("labels have no rounding noise and a real minus sign", () => {
  const { ticks, tickFormatter } = valueAxis([-0.3, 0.3]);
  expect(ticks.map(tickFormatter)).toEqual(["−0.4", "−0.2", "0", "0.2", "0.4"]);
  expect(fixed(-1.256, 2)).toBe("−1.26");
  expect(signed(0.5, 1)).toBe("+0.5");
  expect(signed(-0.5, 1)).toBe("−0.5");
  expect(fixed(-0.3, 0)).toBe("0");
});

test("numbers of any size stay readable", () => {
  expect(fixed(2667.2, 0)).toBe("2,667");
  expect([0.003312, 17.34, -181.4, 2667].map((v) => rounded(v))).toEqual(["0.0033", "17", "−180", "2,700"]);
});

test("small p-values are never shown as zero", () => {
  expect(formatP(0.0456)).toBe("0.046");
  expect(formatP(0.0004)).toBe("< 0.001");
  expect(formatTinyP(0.00001234)).toBe("0.000012");
  expect(formatTinyP(1e-12)).toBe("< 0.000001");
});
