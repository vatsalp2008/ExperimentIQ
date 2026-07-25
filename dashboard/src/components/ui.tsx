import type { ReactNode } from "react";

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

export function Badge({ color, icon, children }: { color: string; icon?: string; children: ReactNode }) {
  return (
    <span
      className="inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-medium"
      style={{ color, background: `color-mix(in srgb, ${color} 12%, transparent)` }}
    >
      {icon && <span aria-hidden>{icon}</span>}
      {children}
    </span>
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
