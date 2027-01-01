import { useEffect, useState } from "react";
import { api, type Benchmark } from "../lib/api";
import { CHECKS, COLORS } from "../lib/theme";
import { Badge, Button, Card, Empty, Stat } from "./ui";

const ms = (v: number) => `${v.toFixed(v < 10 ? 1 : 0)} ms`;

// What the dbt models are for: one question, asked of the raw events and of the mart.
export function BenchmarkCard({ experimentId, onOpen }: {
  experimentId: string;
  onOpen: (sql: string) => void;
}) {
  const [result, setResult] = useState<Benchmark | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let current = true;
    api.benchmark(experimentId)
      .then((r) => { if (current) { setResult(r); setError(null); } })
      .catch((e: Error) => { if (current) setError(e.message); });
    return () => { current = false; };
  }, [experimentId]);

  const title = "Raw events or the mart?";
  const subtitle = "Revenue per user in each group, asked both ways. Best of five runs.";
  if (error) return <Card title={title} subtitle={subtitle}><Empty>Not available: {error}</Empty></Card>;
  if (!result) return <Card title={title} subtitle={subtitle}><Empty>Measuring…</Empty></Card>;

  const slowest = Math.max(result.raw_ms, result.mart_ms);
  const queries = [
    { label: "From raw events", time: result.raw_ms, sql: result.raw_sql },
    { label: "From the mart", time: result.mart_ms, sql: result.mart_sql },
  ];

  return (
    <Card title={title} subtitle={subtitle}>
      {!result.rows_match && (
        <div className="mb-4 flex flex-wrap items-center gap-2 text-xs" style={{ color: "var(--text-primary)" }}>
          <Badge color={CHECKS.fail.color} icon={CHECKS.fail.icon}>The answers differ</Badge>
          The mart is out of date, so the comparison means nothing. Update it with <code>make dbt-build</code>.
        </div>
      )}
      <div className="grid gap-5 lg:grid-cols-[200px_1fr]">
        <Stat label="The mart is" value={`${result.speedup.toFixed(result.speedup < 10 ? 1 : 0)}× faster`}
          sub={`saves ${ms(result.raw_ms - result.mart_ms)} per query`} />
        <div className="flex flex-col justify-center gap-3">
          {queries.map((q) => (
            <div key={q.label} className="grid grid-cols-[110px_1fr_auto] items-center gap-3 text-xs">
              <span style={{ color: "var(--text-secondary)" }}>{q.label}</span>
              <span className="flex items-center gap-2">
                <span className="h-4 min-w-px rounded-r" aria-hidden
                  style={{ width: `calc((100% - 4rem) * ${q.time / slowest})`, background: COLORS.control }} />
                <span className="whitespace-nowrap font-medium tabular" style={{ color: "var(--text-primary)" }}>{ms(q.time)}</span>
              </span>
              <Button secondary onClick={() => onOpen(q.sql)} className="!px-2 !py-0.5 !text-xs">Open query</Button>
            </div>
          ))}
        </div>
      </div>
      <p className="mt-4 text-xs" style={{ color: "var(--text-secondary)" }}>
        Both give the same answer. The raw query goes through all {result.n_events.toLocaleString()} events each time to
        drop bots and duplicates and add up revenue per user. dbt does that once, when the data is loaded. Open either
        query and press Explain to see where its time goes.
      </p>
    </Card>
  );
}
