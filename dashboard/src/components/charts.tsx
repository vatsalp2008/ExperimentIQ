import { COLORS } from "../lib/theme";

// Recharts 3 passes these to a custom tooltip `content`; type them locally
// (the library's exported TooltipProps no longer carries payload/label).
interface TooltipEntry { name?: string; value?: number | string; color?: string }
interface TooltipRenderProps {
  active?: boolean;
  label?: string | number;
  payload?: TooltipEntry[];
}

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

export function ChartTooltip({ active, payload, label }: TooltipRenderProps) {
  if (!active || !payload?.length) return null;
  return (
    <div
      className="rounded-lg border px-3 py-2 text-xs shadow-sm tabular"
      style={{ background: "var(--surface-1)", borderColor: "var(--border)" }}
    >
      {label !== undefined && (
        <div className="mb-1 font-medium" style={{ color: "var(--text-primary)" }}>{label}</div>
      )}
      {payload.map((p) => (
        <div key={p.name} className="flex items-center gap-2">
          <span className="inline-block h-2 w-2 rounded-full" style={{ background: p.color }} />
          <span style={{ color: "var(--text-secondary)" }}>{p.name}</span>
          <span className="ml-auto font-medium" style={{ color: "var(--text-primary)" }}>
            {typeof p.value === "number" ? p.value.toLocaleString(undefined, { maximumFractionDigits: 4 }) : String(p.value)}
          </span>
        </div>
      ))}
    </div>
  );
}

// Legend chip (identity is never color-alone: chip + label).
export function LegendChip({ color, label }: { color: string; label: string }) {
  return (
    <span className="inline-flex items-center gap-1.5 text-xs" style={{ color: "var(--text-secondary)" }}>
      <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: color }} />
      {label}
    </span>
  );
}
