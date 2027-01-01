// Chart color roles — mirror the CSS custom properties (validated palette).
export const COLORS = {
  control: "#2a78d6",
  treatment: "#eb6834",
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

// Fixed decimals with a real minus sign, which lines up with "+" in a column.
export const fixed = (v: number, digits: number) => v.toFixed(digits).replace("-", "−");

export const signed = (v: number, digits: number) => (v >= 0 ? "+" : "") + fixed(v, digits);

// Significance status: color + label (never color alone).
export function significance(p: number, alpha = 0.05) {
  if (p < alpha) return { color: COLORS.good, label: "significant", icon: "✓" };
  if (p < alpha * 2) return { color: COLORS.warning, label: "borderline", icon: "○" };
  return { color: COLORS.critical, label: "not significant", icon: "×" };
}
