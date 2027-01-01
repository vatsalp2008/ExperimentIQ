import type { ReactNode } from "react";
import { COLORS } from "../lib/theme";

export function Card({ title, subtitle, children, className = "" }: {
  title?: string;
  subtitle?: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section
      className={`rounded-xl border p-5 ${className}`}
      style={{ background: "var(--surface-1)", borderColor: "var(--border)" }}
    >
      {title && (
        <header className="mb-4">
          <h2 className="text-sm font-semibold tracking-tight" style={{ color: "var(--text-primary)" }}>
            {title}
          </h2>
          {subtitle && (
            <p className="mt-0.5 text-xs" style={{ color: "var(--text-muted)" }}>{subtitle}</p>
          )}
        </header>
      )}
      {children}
    </section>
  );
}

export function Stat({ label, value, sub, accent }: {
  label: string;
  value: ReactNode;
  sub?: ReactNode;
  accent?: string;
}) {
  return (
    <div className="rounded-lg border p-4" style={{ borderColor: "var(--border)" }}>
      <div className="text-xs" style={{ color: "var(--text-muted)" }}>{label}</div>
      <div className="mt-1 text-2xl font-semibold tabular" style={{ color: accent ?? "var(--text-primary)" }}>
        {value}
      </div>
      {sub && <div className="mt-1 text-xs tabular" style={{ color: "var(--text-secondary)" }}>{sub}</div>}
    </div>
  );
}

// The color sits on the mark and the tint; the words stay in text ink, because
// status colors (yellow above all) are too light to read as text.
export function Badge({ color, icon = "●", children }: { color: string; icon?: string; children: ReactNode }) {
  return (
    <span
      className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-0.5 text-xs font-medium"
      style={{ color: "var(--text-primary)", background: `color-mix(in srgb, ${color} 12%, transparent)` }}
    >
      <span className="text-[0.85em]" style={{ color }} aria-hidden>{icon}</span>
      {children}
    </span>
  );
}

// A value against a limit: the track is a lighter step of the fill's own color.
export function Meter({ value, target, color, label }: {
  value: number;    // 0..1
  target: number;   // 0..1
  color: string;
  label: string;
}) {
  return (
    <div className="relative h-2 w-full rounded-full" role="meter" aria-label={label}
      aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(value * 100)}
      style={{ background: `color-mix(in srgb, ${color} 18%, var(--surface-1))` }}>
      <div className="h-full rounded-full" style={{ width: `${Math.min(value, 1) * 100}%`, background: color }} />
      <div className="absolute -inset-y-1 w-0.5 rounded" title={`target ${Math.round(target * 100)}%`}
        style={{ left: `${target * 100}%`, background: "var(--text-secondary)" }} />
    </div>
  );
}

export function Button({ children, onClick, disabled, secondary, className = "" }: {
  children: ReactNode;
  onClick: () => void;
  disabled?: boolean;
  secondary?: boolean;
  className?: string;
}) {
  return (
    <button type="button" onClick={onClick} disabled={disabled}
      className={`whitespace-nowrap rounded-md border px-3 py-1.5 text-sm font-medium enabled:hover:opacity-85 disabled:opacity-40 ${className}`}
      style={secondary
        ? { borderColor: "var(--border)", color: "var(--text-primary)" }
        : { borderColor: COLORS.control, background: COLORS.control, color: "#fff" }}>
      {children}
    </button>
  );
}

// A labelled form control, with a line of help under it.
export function Field({ label, hint, children }: {
  label: ReactNode; hint?: ReactNode; children: ReactNode;
}) {
  return (
    <label className="flex flex-col gap-1 text-xs" style={{ color: "var(--text-secondary)" }}>
      {label}
      {children}
      {hint && <span style={{ color: "var(--text-muted)" }}>{hint}</span>}
    </label>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return (
    <div className="rounded-lg border border-dashed p-8 text-center text-sm"
      style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}>
      {children}
    </div>
  );
}
