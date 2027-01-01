import type { QueryPlan } from "../lib/api";
import { COLORS } from "../lib/theme";
import { Card, Stat } from "./ui";

// HASH_GROUP_BY -> Hash group by
const readable = (name: string) => name[0] + name.slice(1).toLowerCase().replaceAll("_", " ");

const ms = (v: number) => `${v.toFixed(v < 10 ? 2 : 0)} ms`;

// Where a query spends its time. Every row is one step; a step works on the rows of
// the steps indented under it.
export function QueryPlanCard({ plan }: { plan: QueryPlan }) {
  const work = plan.steps.reduce((sum, s) => sum + s.ms, 0);
  const rowsRead = plan.steps.reduce((sum, s) => sum + (s.rows_read ?? 0), 0);
  const slowest = plan.steps.reduce((a, b) => (b.ms > a.ms ? b : a));
  const share = (v: number) => (work > 0 ? (v / work) * 100 : 0);

  return (
    <Card title="Query plan" subtitle="What DuckDB did to answer the query. Read it from the bottom up.">
      <div className="mb-4 grid gap-3 sm:grid-cols-3">
        <Stat label="Time" value={ms(plan.total_ms)} />
        <Stat label="Rows read" value={rowsRead.toLocaleString()} />
        <Stat label="Most work" value={readable(slowest.name)} sub={`${share(slowest.ms).toFixed(0)}% of it`} />
      </div>
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-xs tabular" style={{ color: "var(--text-primary)" }}>
          <thead>
            <tr className="whitespace-nowrap" style={{ color: "var(--text-secondary)" }}>
              <th className="py-1.5 pr-3 text-left font-semibold">Step</th>
              <th className="px-3 py-1.5 text-right font-semibold">Rows read</th>
              <th className="px-3 py-1.5 text-right font-semibold">Rows out</th>
              <th className="px-3 py-1.5 text-right font-semibold">Work</th>
              <th className="w-28" />
            </tr>
          </thead>
          <tbody>
            {plan.steps.map((step, i) => (
              <tr key={i} className="border-t align-top" style={{ borderColor: "var(--gridline)" }}>
                <td className="min-w-64 py-1.5 pr-3" style={{ paddingLeft: step.depth * 14 }}>
                  <div className="font-medium">{readable(step.name)}</div>
                  <div className="line-clamp-3 font-mono text-[11px] break-words" title={step.detail}
                    style={{ color: "var(--text-secondary)" }}>{step.detail}</div>
                </td>
                <td className="px-3 py-1.5 text-right">{step.rows_read?.toLocaleString()}</td>
                <td className="px-3 py-1.5 text-right">{step.rows.toLocaleString()}</td>
                <td className="px-3 py-1.5 text-right whitespace-nowrap">{ms(step.ms)}</td>
                <td className="py-2">
                  <div className="h-2 min-w-px rounded-r" aria-hidden
                    style={{ width: `${share(step.ms)}%`, background: COLORS.control }} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="mt-3 text-xs" style={{ color: "var(--text-secondary)" }}>
        Steps run on several CPU threads at once. Work adds up the time of all threads, so it can be far more than
        the time you wait. Measuring every step also makes the query itself slower than with Run. Quick steps that
        only pick or rename columns are left out.
      </p>
    </Card>
  );
}
