// Chart color roles — mirror the CSS custom properties (validated palette).
export const COLORS = {
  control: "#2a78d6",
  treatment: "#eb6834",
  third: "#6a4ce2", // a series that is neither group; validated next to the orange
  good: "#0ca30c",
  warning: "#fab219",
  critical: "#d03b3b",
  gridline: "#e1e0d9",
  baseline: "#c3c2b7",
  muted: "#898781",
  text: "#0b0b0b",
  textSecondary: "#52514e",
  surface: "#fcfcfb",
} as const;

export const variantColor = (variant: string) =>
  variant === "treatment" ? COLORS.treatment : COLORS.control;

// Recessive axis / grid styling shared across charts (dataviz: muted chrome).
export const axisProps = {
  tick: { fill: COLORS.muted, fontSize: 11 },
  stroke: COLORS.baseline,
  tickLine: false,
} as const;

export const gridProps = {
  stroke: COLORS.gridline,
  strokeDasharray: "0",
  vertical: false,
} as const;

// Text and number inputs, and selects.
export const inputProps = {
  className: "w-full rounded-md border px-3 py-1.5 text-sm",
  style: {
    borderColor: "var(--border)", background: "var(--surface-1)", color: "var(--text-primary)",
  },
} as const;

// Ship verdict: color + icon + label (never color alone).
export const VERDICTS = {
  ship: { color: COLORS.good, label: "Ship", icon: "✓" },
  keep_running: { color: COLORS.warning, label: "Keep running", icon: "○" },
  do_not_ship: { color: COLORS.critical, label: "Do not ship", icon: "×" },
  invalid: { color: COLORS.critical, label: "Invalid", icon: "×" },
} as const;

export const CHECKS = {
  pass: { color: COLORS.good, icon: "✓" },
  warn: { color: COLORS.warning, icon: "!" },
  fail: { color: COLORS.critical, icon: "×" },
} as const;

export const CHANGES = {
  better: { color: COLORS.good, label: "better", icon: "✓" },
  worse: { color: COLORS.critical, label: "worse", icon: "×" },
  none: { color: COLORS.muted, label: "no clear change", icon: "○" },
} as const;

export const formatP = (p: number) => (p < 0.001 ? "< 0.001" : p.toFixed(3));

// Two significant digits, however small: for comparing p-values with each other.
export const SMALLEST_P = 1e-6;
export const formatTinyP = (p: number) =>
  p <= SMALLEST_P ? "< 0.000001" : p.toLocaleString("en-US", { maximumSignificantDigits: 2 });

// A moment, by the reader's own clock: Jan 1, 9:29:00 PM.
export const formatTime = (time: string) =>
  new Date(time).toLocaleString("en-US", {
    month: "short", day: "numeric", hour: "numeric", minute: "2-digit", second: "2-digit",
  });

// A limit or target in a chart, as opposed to data.
export const referenceLine = {
  stroke: COLORS.textSecondary, strokeWidth: 1.5, strokeDasharray: "6 4",
} as const;

// Round steps (1, 2 or 5 times a power of ten) that cover lo to hi, about five of them.
export function ticksFor(lo: number, hi: number): number[] {
  const rough = (hi - lo) / 5 || 1;
  const unit = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 5].map((m) => m * unit).find((s) => s >= rough) ?? 10 * unit;
  const first = Math.floor(lo / step);
  const last = Math.ceil(hi / step);
  return Array.from({ length: last - first + 1 }, (_, i) => (first + i) * step);
}

// An axis that fits these values (and zero, unless told otherwise), with its labels
// free of rounding noise.
export function valueAxis(values: number[], { zero = true } = {}) {
  const fit = zero ? [0, ...values] : values;
  const ticks = ticksFor(Math.min(...fit), Math.max(...fit));
  return {
    ...axisProps, ticks, domain: [ticks[0], ticks[ticks.length - 1]], interval: 0,
    tickFormatter: (v: number) =>
      v.toLocaleString("en-US", { maximumSignificantDigits: 6 }).replace("-", "−"),
  };
}

// Fixed decimals with a real minus sign, which lines up with "+" in a column. What
// rounds to zero has no sign.
export const fixed = (v: number, digits: number) =>
  v.toLocaleString("en-US", {
    minimumFractionDigits: digits, maximumFractionDigits: digits, signDisplay: "negative",
  }).replace("-", "−");

export const signed = (v: number, digits: number) => (v >= 0 ? "+" : "") + fixed(v, digits);

export const interval = (lower: number, upper: number, digits: number) =>
  `[${fixed(lower, digits)}, ${fixed(upper, digits)}]`;

// As many digits as it takes to compare effects: 0.0033 and 180, not 1.8e+2.
export const rounded = (v: number, digits = 2) =>
  v.toLocaleString("en-US", { maximumSignificantDigits: digits }).replace("-", "−");
