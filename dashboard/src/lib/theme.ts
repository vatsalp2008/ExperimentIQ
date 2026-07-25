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

// Significance status: color + label (never color alone).
export function significance(p: number, alpha = 0.05) {
  if (p < alpha) return { color: COLORS.good, label: "significant", icon: "✓" };
  if (p < alpha * 2) return { color: COLORS.warning, label: "borderline", icon: "○" };
  return { color: COLORS.critical, label: "not significant", icon: "×" };
}
