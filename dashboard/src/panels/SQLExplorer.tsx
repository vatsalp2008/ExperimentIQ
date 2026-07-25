import { useState } from "react";
import { api, type QueryResult } from "../lib/api";
import { Card, Empty } from "../components/ui";
import { COLORS } from "../lib/theme";

const TEMPLATES: { label: string; sql: string }[] = [
  {
    label: "Daily conversion by variant",
    sql: "select variant, event_date, round(conversion_rate, 4) as conv\nfrom metric_timeseries\norder by event_date, variant\nlimit 50",
  },
  {
    label: "Summary per variant",
    sql: "select variant, n_users, round(mean_revenue, 2) as mean_rev,\n       round(conversion_rate, 4) as conv\nfrom experiment_summary order by variant",
  },
  {
    label: "Revenue percentiles by variant",
    sql: "select variant,\n  round(quantile_cont(revenue, 0.5), 2) as p50,\n  round(quantile_cont(revenue, 0.95), 2) as p95\nfrom experiment_metrics group by variant order by variant",
  },
];

export default function SQLExplorer() {
  const [sql, setSql] = useState(TEMPLATES[0].sql);
  const [result, setResult] = useState<QueryResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [ms, setMs] = useState<number | null>(null);

  async function run() {
    setError(null);
    setResult(null);
    const t0 = performance.now();
    try {
      setResult(await api.query(sql));
      setMs(performance.now() - t0);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return (
    <div className="flex flex-col gap-5">
      <Card title="Query explorer" subtitle="Read-only SQL against the DuckDB warehouse">
        <div className="mb-2 flex flex-wrap gap-1.5">
          {TEMPLATES.map((t) => (
            <button key={t.label} onClick={() => setSql(t.sql)}
              className="rounded border px-2 py-0.5 text-xs hover:bg-black/5"
              style={{ borderColor: "var(--border)", color: "var(--text-secondary)" }}>
              {t.label}
            </button>
          ))}
        </div>
        <textarea
          value={sql}
          onChange={(e) => setSql(e.target.value)}
          spellCheck={false}
          rows={7}
          className="w-full rounded-md border p-3 font-mono text-xs"
          style={{ borderColor: "var(--border)", background: "var(--surface-1)", color: "var(--text-primary)" }}
        />
        <div className="mt-2 flex items-center gap-3">
          <button onClick={run} className="rounded-md px-3 py-1.5 text-sm font-medium text-white"
            style={{ background: COLORS.control }}>Run</button>
          {ms !== null && !error && (
            <span className="text-xs tabular" style={{ color: "var(--text-muted)" }}>
              {result?.row_count ?? 0} rows{result?.truncated ? " (truncated)" : ""} · {ms.toFixed(0)} ms
            </span>
          )}
        </div>
        {error && <p className="mt-2 text-xs" style={{ color: COLORS.critical }}>{error}</p>}
      </Card>

      {result && (
        <Card title="Result">
          {result.rows.length === 0 ? (
            <Empty>No rows.</Empty>
          ) : (
            <div className="max-h-[420px] overflow-auto">
              <table className="w-full border-collapse text-xs">
                <thead className="sticky top-0" style={{ background: "var(--surface-1)" }}>
                  <tr>
                    {result.columns.map((c) => (
                      <th key={c} className="border-b px-3 py-1.5 text-left font-semibold tabular"
                        style={{ borderColor: "var(--border)", color: "var(--text-secondary)" }}>{c}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {result.rows.map((row, i) => (
                    <tr key={i}>
                      {row.map((v, j) => (
                        <td key={j} className="border-b px-3 py-1 tabular"
                          style={{ borderColor: "var(--gridline)", color: "var(--text-primary)" }}>
                          {v === null ? "∅" : String(v)}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}
    </div>
  );
}
