import { useRef, useState } from "react";
import { api, type QueryPlan, type QueryResult } from "../lib/api";
import { BenchmarkCard } from "../components/BenchmarkCard";
import { QueryPlanCard } from "../components/QueryPlanCard";
import { Button, Card, Empty } from "../components/ui";
import { useStore } from "../lib/store";
import { CHECKS } from "../lib/theme";

// Questions to start from, about the experiment picked at the top of the page.
const TEMPLATES: { label: string; sql: (experimentId: string) => string }[] = [
  {
    label: "Daily conversion by variant",
    sql: (id) => `select event_date, variant, round(conversion_rate, 4) as conversion_rate
from metric_timeseries
where experiment_id = '${id}'
order by event_date, variant`,
  },
  {
    label: "Summary per variant",
    sql: (id) => `select variant, n_users, round(mean_revenue, 2) as revenue_per_user,
       round(conversion_rate, 4) as conversion_rate
from experiment_summary
where experiment_id = '${id}'
order by variant`,
  },
  {
    label: "Revenue percentiles by variant",
    sql: (id) => `select variant,
       round(quantile_cont(revenue, 0.5), 2) as p50,
       round(quantile_cont(revenue, 0.95), 2) as p95
from experiment_metrics
where experiment_id = '${id}'
group by variant
order by variant`,
  },
  {
    label: "p99 revenue by country and variant",
    sql: (id) => `select country, variant, count(*) as users,
       round(quantile_cont(revenue, 0.99), 2) as p99_revenue
from experiment_metrics
join stg_user_covariates using (user_id)
where experiment_id = '${id}'
group by country, variant
order by country, variant`,
  },
  {
    label: "Funnel by variant",
    sql: (id) => `-- How far users got. A step counts only if it came after the one before.
select variant, count(*) as users,
       sum(reached_pageview) as viewed, sum(reached_click) as clicked,
       sum(reached_cart) as added_to_cart, sum(reached_purchase) as bought,
       round(clicked / nullif(viewed, 0), 4) as view_to_click,
       round(added_to_cart / nullif(clicked, 0), 4) as click_to_cart,
       round(bought / nullif(added_to_cart, 0), 4) as cart_to_purchase
from int_user_funnel
where experiment_id = '${id}'
group by variant
order by variant`,
  },
  {
    label: "Load time by device and variant",
    sql: (id) => `select device_type, variant, count(*) as page_loads,
       round(quantile_cont(load_time_ms, 0.5)) as median_ms,
       round(quantile_cont(load_time_ms, 0.95)) as p95_ms
from int_experiment_users
where experiment_id = '${id}' and load_time_ms is not null
group by device_type, variant
order by device_type, variant`,
  },
  {
    label: "Traffic by hour of the day",
    sql: (id) => `select hour(event_ts) as hour, count(*) as pageviews,
       bar(count(*), 0, max(count(*)) over (), 40) as " "
from int_experiment_users
where experiment_id = '${id}' and event_type = 'pageview'
group by hour
order by hour`,
  },
  {
    label: "Users with several assignments",
    sql: (id) => `-- Should find nobody: a user is assigned once per experiment.
select user_id, count(*) as assignments, count(distinct variant) as variants
from raw.assignments
where experiment_id = '${id}'
group by user_id
having count(*) > 1
order by assignments desc, user_id`,
  },
];

type Answer =
  | { kind: "rows"; result: QueryResult; ms: number }
  | { kind: "plan"; plan: QueryPlan }
  | { kind: "error"; message: string };

export default function SQLExplorer() {
  const selectedId = useStore((s) => s.selectedId) ?? "";
  const starting = useStore((s) => s.loading && !s.selectedId); // the templates need the experiment
  const [template, setTemplate] = useState(TEMPLATES[0]);
  const [typed, setTyped] = useState<string | null>(null); // null: the template as it is
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [busy, setBusy] = useState(false);
  const editor = useRef<HTMLTextAreaElement>(null);
  const sql = typed ?? template.sql(selectedId);

  // The answer on screen belongs to the query before, so it goes too.
  function openTemplate(t: typeof template) {
    setTemplate(t);
    setTyped(null);
    setAnswer(null);
  }

  function openQuery(query: string) {
    setTyped(query);
    setAnswer(null);
    editor.current?.focus(); // scrolls up to it
  }

  async function ask(question: () => Promise<Answer>) {
    setBusy(true);
    try {
      setAnswer(await question());
    } catch (e) {
      setAnswer({ kind: "error", message: (e as Error).message });
    } finally {
      setBusy(false);
    }
  }

  const run = () => ask(async () => {
    const start = performance.now();
    const result = await api.query(sql);
    return { kind: "rows", result, ms: performance.now() - start };
  });
  const explain = () => ask(async () => ({ kind: "plan", plan: await api.explain(sql) }));

  return (
    <div className="flex flex-col gap-5">
      <Card title="Query explorer" subtitle="Read-only SQL against the DuckDB warehouse">
        <div className="mb-2 flex flex-wrap gap-1.5">
          {TEMPLATES.map((t) => (
            <button key={t.label} onClick={() => openTemplate(t)}
              className="rounded border px-2 py-0.5 text-xs hover:bg-black/5"
              style={{ borderColor: "var(--border)", color: "var(--text-secondary)" }}>
              {t.label}
            </button>
          ))}
        </div>
        <textarea
          ref={editor}
          aria-label="SQL query"
          value={sql}
          onChange={(e) => setTyped(e.target.value)}
          readOnly={starting}
          spellCheck={false}
          rows={Math.min(Math.max(sql.split("\n").length, 8), 20)}
          className="w-full rounded-md border p-3 font-mono text-xs"
          style={{ borderColor: "var(--border)", background: "var(--surface-1)", color: "var(--text-primary)" }}
        />
        <div className="mt-2 flex items-center gap-3">
          <Button onClick={run} disabled={busy || starting}>Run</Button>
          <Button onClick={explain} disabled={busy || starting} secondary>Explain</Button>
          {answer?.kind === "rows" && (
            <span className="text-xs tabular" style={{ color: "var(--text-muted)" }}>
              {answer.result.row_count} rows{answer.result.truncated ? " (truncated)" : ""} · {answer.ms.toFixed(0)} ms
            </span>
          )}
        </div>
        {answer?.kind === "error" && (
          <div className="mt-3 flex gap-2 text-xs" role="alert">
            <span style={{ color: CHECKS.fail.color }} aria-hidden>{CHECKS.fail.icon}</span>
            <pre className="overflow-x-auto font-mono" style={{ color: "var(--text-primary)" }}>{answer.message}</pre>
          </div>
        )}
      </Card>

      {answer?.kind === "rows" && <ResultCard result={answer.result} />}
      {answer?.kind === "plan" && <QueryPlanCard plan={answer.plan} />}

      {selectedId && (
        <BenchmarkCard key={selectedId} experimentId={selectedId} onOpen={openQuery} />
      )}
    </div>
  );
}

function ResultCard({ result }: { result: QueryResult }) {
  return (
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
  );
}
