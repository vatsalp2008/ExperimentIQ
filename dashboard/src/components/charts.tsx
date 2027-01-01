// Recharts 3 passes these to a custom tooltip `content`; type them locally
// (the library's exported TooltipProps no longer carries payload/label).
interface TooltipEntry { name?: string; value?: number | string | [number, number]; color?: string }
interface TooltipRenderProps {
  active?: boolean;
  label?: string | number;
  payload?: TooltipEntry[];
  format?: (value: number) => string;
  unit?: string; // what the x-axis counts: "day" turns 4 into "day 4"
}

const upTo4Decimals = (v: number) =>
  v.toLocaleString(undefined, { maximumFractionDigits: 4 }).replace("-", "−");

export function ChartTooltip({ active, payload, label, format = upTo4Decimals, unit }: TooltipRenderProps) {
  if (!active || !payload?.length) return null;
  return (
    <div
      className="rounded-lg border px-3 py-2 text-xs shadow-sm tabular"
      style={{ background: "var(--surface-1)", borderColor: "var(--border)" }}
    >
      {label !== undefined && (
        <div className="mb-1 font-medium" style={{ color: "var(--text-primary)" }}>
          {unit ? `${unit} ${label}` : label}
        </div>
      )}
      {payload.map((p) => (
        <div key={p.name} className="flex items-center gap-2">
          <span className="inline-block h-2 w-2 rounded-full" style={{ background: p.color }} />
          <span style={{ color: "var(--text-secondary)" }}>{p.name}</span>
          <span className="ml-auto font-medium" style={{ color: "var(--text-primary)" }}>
            {typeof p.value === "number" ? format(p.value)
              : Array.isArray(p.value) ? p.value.map(format).join(" to ") : p.value}
          </span>
        </div>
      ))}
    </div>
  );
}

// Legend chip (identity is never color-alone: chip + label). Dashed for a limit.
export function LegendChip({ color, label, dashed }: { color: string; label: string; dashed?: boolean }) {
  return (
    <span className="inline-flex items-center gap-1.5 text-xs" style={{ color: "var(--text-secondary)" }}>
      {dashed
        ? <span className="inline-block w-4 border-t-[1.5px] border-dashed" style={{ borderColor: color }} />
        : <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: color }} />}
      {label}
    </span>
  );
}
