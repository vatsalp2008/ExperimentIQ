import { useState } from "react";
import {
  Area, CartesianGrid, ComposedChart, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { useStore } from "../lib/store";
import type { Decision, MetricInfo, Results } from "../lib/api";
import { Button, Card, Empty, Meter } from "../components/ui";
import { ChartTooltip } from "../components/charts";
import { MetricsTable } from "../components/MetricsTable";
import { NoResults } from "../components/NoResults";
import { SequentialCard } from "../components/SequentialCard";
import {
  CHECKS, COLORS, VERDICTS, axisProps, fixed, formatP, gridProps, signed, valueAxis,
} from "../lib/theme";
import { useLiveMetrics } from "../hooks/useLiveMetrics";

// The verdict, and every check behind it with its reason.
function DecisionBanner({ decision, n }: { decision: Decision; n: string }) {
  const v = VERDICTS[decision.verdict];
  return (
    <section
      className="rounded-xl border px-5 py-4"
      style={{ borderColor: "var(--border)", background: `color-mix(in srgb, ${v.color} 8%, var(--surface-1))` }}
    >
      <div className="flex items-start gap-3">
        <span className="text-lg leading-6" style={{ color: v.color }} aria-hidden>{v.icon}</span>
        <div>
          <h2 className="text-base font-semibold" style={{ color: "var(--text-primary)" }}>{v.label}</h2>
          <p className="text-sm" style={{ color: "var(--text-secondary)" }}>{decision.reason}</p>
        </div>
        <div className="ml-auto whitespace-nowrap text-xs tabular" style={{ color: "var(--text-muted)" }}>{n}</div>
      </div>
      <ul className="mt-3 grid gap-x-6 gap-y-2 border-t pt-3 sm:grid-cols-2" style={{ borderColor: "var(--border)" }}>
        {decision.checks.map((c) => (
          <li key={c.name} className="flex gap-2 text-xs">
            <span className="w-3 shrink-0 text-center font-semibold" style={{ color: CHECKS[c.status].color }}
              role="img" aria-label={c.status}>{CHECKS[c.status].icon}</span>
            <span style={{ color: "var(--text-secondary)" }}>
              <span className="font-medium" style={{ color: "var(--text-primary)" }}>{c.label}.</span> {c.detail}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

function LiveStream({ experimentId, metric }: { experimentId: string; metric: MetricInfo }) {
  const { days, status, start, stop } = useLiveMetrics(experimentId);
  const data = days.map((d) => ({ day: d.day, effect: d.estimate, interval: [d.ci_lower, d.ci_upper] }));
  return (
    <Card title="Live metric stream"
      subtitle={`Replays the experiment over a WebSocket: the change in ${metric.label.toLowerCase()}${metric.unit && ` in ${metric.unit}`} with its 95% interval, narrowing as data comes in`}>
      <div className="mb-3 flex items-center gap-2">
        <Button onClick={() => start(200)}>{status === "streaming" ? "Streaming…" : "Replay"}</Button>
        <Button onClick={stop} secondary>Stop</Button>
        <span className="text-xs" style={{ color: "var(--text-muted)" }}>
          {status === "complete" ? "complete" : status === "error" ? "error" : `${days.length} days`}
        </span>
      </div>
      {data.length === 0 ? (
        <Empty>Press Replay to watch the estimate settle, day by day.</Empty>
      ) : (
        <ResponsiveContainer width="100%" height={220}>
          <ComposedChart data={data} margin={{ top: 8, right: 16, bottom: 4, left: 4 }}>
            <CartesianGrid {...gridProps} />
            <XAxis dataKey="day" {...axisProps} label={{ value: "day", position: "insideBottom", offset: -2, fill: COLORS.muted, fontSize: 11 }} />
            <YAxis {...valueAxis(days.flatMap((d) => [d.ci_lower, d.ci_upper]))} width={56} />
            <ReferenceLine y={0} stroke={COLORS.baseline} />
            <Tooltip content={<ChartTooltip unit="day" />} />
            <Area dataKey="interval" name="95% interval" stroke="none" fill={COLORS.treatment} fillOpacity={0.12}
              activeDot={false} isAnimationActive={false} />
            <Line dataKey="effect" name="change" stroke={COLORS.treatment} strokeWidth={2} dot={false} isAnimationActive={false} />
          </ComposedChart>
        </ResponsiveContainer>
      )}
    </Card>
  );
}

// What CUPED bought: a narrower interval from the same data.
function CupedCard({ results, compare, onCompare }: {
  results: Results; compare: boolean; onCompare: (on: boolean) => void;
}) {
  return (
    <Card title="CUPED variance reduction" subtitle="Removes what each user's past spending already predicted">
      <div className="flex flex-col gap-3">
        {results.metrics.map((m) => m.cuped && m.unadjusted && (
          <div key={m.name}>
            <div className="flex items-baseline justify-between">
              <span className="text-xs" style={{ color: "var(--text-secondary)" }}>{m.label}</span>
              <span className="text-lg font-semibold">−{m.cuped.variance_reduction_pct.toFixed(1)}%</span>
            </div>
            <div className="text-xs tabular" style={{ color: "var(--text-muted)" }}>
              correlation {m.cuped.correlation.toFixed(2)}, 95% CI width{" "}
              {(m.unadjusted.ci_upper - m.unadjusted.ci_lower).toFixed(3)} → {(m.test.ci_upper - m.test.ci_lower).toFixed(3)}
            </div>
          </div>
        ))}
        <label className="flex items-center gap-2 border-t pt-3 text-xs"
          style={{ borderColor: "var(--border)", color: "var(--text-secondary)" }}>
          <input type="checkbox" checked={compare} onChange={(e) => onCompare(e.target.checked)} />
          Show the results without CUPED alongside
        </label>
      </div>
    </Card>
  );
}

// Was the experiment big enough to find the smallest change worth having?
function PowerCard({ results }: { results: Results }) {
  const { power, metrics: [primary] } = results;
  if (!power) {
    return <Card title="Enough users?"><Empty>Not enough data to estimate power.</Empty></Card>;
  }
  const enough = power.current_n >= power.required_n;
  const effect = Math.round((power.min_effect / primary.baseline) * 100);
  return (
    <Card title="Enough users?" subtitle={`Power to detect a ${effect}% change in ${primary.label.toLowerCase()}`}>
      <div className="mb-3 flex items-baseline justify-between">
        <span className="text-2xl font-semibold">{Math.round(power.achieved_power * 100)}%</span>
        <span className="text-xs" style={{ color: "var(--text-muted)" }}>target {Math.round(power.target_power * 100)}%</span>
      </div>
      <Meter value={power.achieved_power} target={power.target_power}
        color={enough ? COLORS.good : COLORS.warning} label="Statistical power" />
      <p className="mt-3 text-xs" style={{ color: "var(--text-secondary)" }}>
        {enough
          ? `${power.current_n.toLocaleString()} users; about ${power.required_n.toLocaleString()} were needed.`
          : `${power.current_n.toLocaleString()} of about ${power.required_n.toLocaleString()} users needed.`}
      </p>
    </Card>
  );
}

// One question, asked both ways.
function ConversionCard({ results }: { results: Results }) {
  // The Bayesian model uses conversions without CUPED, so compare like with like.
  const conversion = results.metrics.find((m) => m.name === "conversion_rate")?.unadjusted;
  const b = results.bayesian;
  if (!conversion) {
    return <Card title="Frequentist vs Bayesian"><Empty>Nobody has bought anything yet.</Empty></Card>;
  }
  return (
    <Card title="Frequentist vs Bayesian" subtitle="The same conversions per user, two ways of deciding">
      <div className="grid gap-5 lg:grid-cols-2">
        <div className="rounded-lg border p-4" style={{ borderColor: "var(--border)" }}>
          <div className="mb-2 text-xs font-semibold" style={{ color: "var(--text-muted)" }}>
            Frequentist (Welch's t-test)
          </div>
          <div className="text-2xl font-semibold">p = {formatP(conversion.p_value)}</div>
          <div className="mt-1 text-xs" style={{ color: "var(--text-secondary)" }}>
            How often chance alone would show a gap this big. {conversion.significant ? "Rare enough to reject “no effect”." : "Too often to rule out “no effect”."}
          </div>
        </div>
        <div className="rounded-lg border p-4" style={{ borderColor: "var(--border)" }}>
          <div className="mb-2 text-xs font-semibold" style={{ color: "var(--text-muted)" }}>
            Bayesian (Beta-Binomial)
          </div>
          <div className="text-2xl font-semibold">{(b.prob_treatment_better * 100).toFixed(1)}%</div>
          <div className="mt-1 text-xs" style={{ color: "var(--text-secondary)" }}>
            Probability that treatment converts better. Expected lift {signed(b.expected_absolute_lift, 4)}, 95% credible
            interval [{fixed(b.ci_lower, 4)}, {fixed(b.ci_upper, 4)}].
          </div>
          <div className="mt-2 text-xs tabular" style={{ color: "var(--text-muted)" }}>
            Expected loss — ship treatment {b.expected_loss_treatment.toExponential(2)} · ship control {b.expected_loss_control.toExponential(2)}
          </div>
        </div>
      </div>
    </Card>
  );
}

export default function LiveResults() {
  const results = useStore((s) => s.results);
  const [compareRaw, setCompareRaw] = useState(false);

  if (!results) return <NoResults />;

  return (
    <div className="flex flex-col gap-5">
      <DecisionBanner
        decision={results.decision}
        n={`N = ${results.n_control.toLocaleString()} / ${results.n_treatment.toLocaleString()}`}
      />

      <Card title="Metrics" subtitle="Treatment against control. The bars show each change in percent, on one shared scale.">
        <MetricsTable metrics={results.metrics} compareRaw={compareRaw} />
        {results.without_data.length > 0 && (
          <p className="mt-3 text-xs" style={{ color: "var(--text-muted)" }}>
            No data for: {results.without_data.join(", ")}.
          </p>
        )}
      </Card>

      <SequentialCard results={results} />

      <div className="grid gap-5 lg:grid-cols-2">
        <CupedCard results={results} compare={compareRaw} onCompare={setCompareRaw} />
        <PowerCard results={results} />
      </div>

      <ConversionCard results={results} />

      <LiveStream key={results.experiment_id} experimentId={results.experiment_id} metric={results.metrics[0]} />
    </div>
  );
}
