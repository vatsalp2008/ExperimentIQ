import { useState } from "react";
import {
  CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { useStore } from "../lib/store";
import type { Decision, TestResult } from "../lib/api";
import { Badge, Card, Empty, Stat } from "../components/ui";
import { ChartTooltip } from "../components/charts";
import { CHECKS, COLORS, VERDICTS, significance, axisProps, gridProps } from "../lib/theme";
import { useLiveMetrics } from "../hooks/useLiveMetrics";

// Horizontal confidence-interval bar for one metric (its own local scale).
function CIBar({ lo, hi, est, color = COLORS.control }: { lo: number; hi: number; est: number; color?: string }) {
  const min = Math.min(0, lo);
  const max = Math.max(0, hi);
  const span = max - min || 1;
  const pct = (v: number) => ((v - min) / span) * 100;
  return (
    <svg width="100%" height="22" preserveAspectRatio="none" viewBox="0 0 100 22" className="overflow-visible">
      {/* zero reference */}
      <line x1={pct(0)} x2={pct(0)} y1={2} y2={20} stroke={COLORS.baseline} strokeWidth={0.5} />
      {/* interval */}
      <rect x={pct(lo)} y={9} width={Math.max(pct(hi) - pct(lo), 0.5)} height={4} rx={2} fill={color} opacity={0.35} />
      {/* point estimate */}
      <circle cx={pct(est)} cy={11} r={3} fill={color} />
    </svg>
  );
}

function MetricRow({ label, r, color }: { label: string; r: TestResult; color?: string }) {
  const s = significance(r.p_value);
  return (
    <tr>
      <td className="py-2 pr-3 text-sm" style={{ color: "var(--text-primary)" }}>{label}</td>
      <td className="py-2 pr-3 text-right text-sm font-medium tabular" style={{ color: "var(--text-primary)" }}>
        {r.estimate >= 0 ? "+" : ""}{r.estimate.toFixed(4)}
      </td>
      <td className="w-40 py-2 pr-3"><CIBar lo={r.ci_lower} hi={r.ci_upper} est={r.estimate} color={color} /></td>
      <td className="py-2 pr-3 text-right text-xs tabular" style={{ color: "var(--text-secondary)" }}>
        [{r.ci_lower.toFixed(3)}, {r.ci_upper.toFixed(3)}]
      </td>
      <td className="py-2 pr-3 text-right text-sm tabular" style={{ color: "var(--text-primary)" }}>{r.p_value.toExponential(2)}</td>
      <td className="py-2 text-right"><Badge color={s.color} icon={s.icon}>{s.label}</Badge></td>
    </tr>
  );
}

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

function LiveStream({ experimentId }: { experimentId: string }) {
  const { ticks, status, start, stop } = useLiveMetrics(experimentId);
  const data = ticks.map((t) => ({ day: t.day, "conversion Δ": t.cumulative_conversion_delta }));
  return (
    <Card title="Live metric stream" subtitle="Replays the experiment day-by-day over a WebSocket">
      <div className="mb-3 flex items-center gap-2">
        <button onClick={() => start(200)} className="rounded-md px-3 py-1.5 text-sm font-medium text-white"
          style={{ background: COLORS.control }}>
          {status === "streaming" ? "Streaming…" : "Replay"}
        </button>
        <button onClick={stop} className="rounded-md border px-3 py-1.5 text-sm"
          style={{ borderColor: "var(--border)", color: "var(--text-secondary)" }}>Stop</button>
        <span className="text-xs" style={{ color: "var(--text-muted)" }}>
          {status === "complete" ? "complete" : status === "error" ? "error" : `${ticks.length} days`}
        </span>
      </div>
      {data.length === 0 ? (
        <Empty>Press Replay to stream cumulative treatment effect over time.</Empty>
      ) : (
        <ResponsiveContainer width="100%" height={220}>
          <LineChart data={data} margin={{ top: 8, right: 16, bottom: 4, left: 4 }}>
            <CartesianGrid {...gridProps} />
            <XAxis dataKey="day" {...axisProps} label={{ value: "day", position: "insideBottom", offset: -2, fill: COLORS.muted, fontSize: 11 }} />
            <YAxis {...axisProps} width={56} />
            <ReferenceLine y={0} stroke={COLORS.baseline} />
            <Tooltip content={<ChartTooltip />} />
            <Line type="monotone" dataKey="conversion Δ" stroke={COLORS.treatment} strokeWidth={2} dot={false} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      )}
    </Card>
  );
}

export default function LiveResults() {
  const { results, selectedId } = useStore();
  const [cuped, setCuped] = useState(true);

  if (!results) return <Empty>No results yet — seed &amp; build the warehouse, then select an experiment.</Empty>;

  const revenue = cuped ? results.revenue_cuped_welch : results.revenue_welch;

  return (
    <div className="flex flex-col gap-5">
      <DecisionBanner
        decision={results.decision}
        n={`N = ${results.n_control.toLocaleString()} / ${results.n_treatment.toLocaleString()}`}
      />

      <Card title="Primary & guardrail metrics" subtitle="Δ = treatment − control, 95% CI, significance">
        <table className="w-full border-collapse">
          <thead>
            <tr className="text-left text-xs" style={{ color: "var(--text-muted)" }}>
              <th className="pb-1 font-normal">Metric</th>
              <th className="pb-1 text-right font-normal">Δ</th>
              <th className="pb-1 font-normal">Interval</th>
              <th className="pb-1 text-right font-normal">95% CI</th>
              <th className="pb-1 text-right font-normal">p</th>
              <th className="pb-1 text-right font-normal">Result</th>
            </tr>
          </thead>
          <tbody>
            <MetricRow label={`revenue ${cuped ? "(CUPED)" : "(Welch)"}`} r={revenue} color={COLORS.treatment} />
            <MetricRow label="purchase_rate (delta)" r={results.purchase_rate_delta} color={COLORS.control} />
            <MetricRow label="ctr (delta)" r={results.ctr_delta} color={COLORS.control} />
          </tbody>
        </table>
      </Card>

      <div className="grid gap-5 lg:grid-cols-3">
        <Card title="CUPED variance reduction">
          <label className="mb-3 flex items-center gap-2 text-xs" style={{ color: "var(--text-secondary)" }}>
            <input type="checkbox" checked={cuped} onChange={(e) => setCuped(e.target.checked)} />
            Apply CUPED to the revenue row
          </label>
          <Stat label="Variance reduced" value={`${results.cuped.variance_reduction_pct.toFixed(1)}%`} accent={COLORS.good}
            sub={`covariate ρ = ${results.cuped.correlation.toFixed(3)}`} />
          <p className="mt-3 text-xs" style={{ color: "var(--text-muted)" }}>
            Raw CI width {(results.revenue_welch.ci_upper - results.revenue_welch.ci_lower).toFixed(3)} →
            CUPED {(results.revenue_cuped_welch.ci_upper - results.revenue_cuped_welch.ci_lower).toFixed(3)}.
          </p>
        </Card>

        <Card title="Sequential testing">
          <Stat label="Always-valid p (mSPRT)" value={results.always_valid_p.toFixed(4)}
            sub="valid at any sample size — safe to peek" />
          <p className="mt-3 text-xs" style={{ color: "var(--text-muted)" }}>O'Brien-Fleming 5-look nominal bounds:</p>
          <div className="mt-1 flex flex-wrap gap-1">
            {results.obf_nominal_boundaries.map((b, i) => (
              <span key={i} className="rounded border px-1.5 py-0.5 text-xs tabular"
                style={{ borderColor: "var(--border)", color: "var(--text-secondary)" }}>{b.toFixed(4)}</span>
            ))}
          </div>
        </Card>

        <Card title="Multiple testing (BH)">
          <ul className="flex flex-col gap-2">
            {Object.entries(results.corrected).map(([name, v]) => (
              <li key={name} className="flex items-center justify-between text-sm">
                <span style={{ color: "var(--text-secondary)" }}>{name}</span>
                <Badge color={v.reject ? COLORS.good : COLORS.muted} icon={v.reject ? "✓" : "○"}>
                  {v.reject ? "reject null" : "keep"}
                </Badge>
              </li>
            ))}
          </ul>
        </Card>
      </div>

      <Card title="Frequentist vs Bayesian" subtitle="The same conversion data, two decision frameworks">
        <div className="grid gap-5 lg:grid-cols-2">
          <div className="rounded-lg border p-4" style={{ borderColor: "var(--border)" }}>
            <div className="mb-2 text-xs font-semibold uppercase tracking-wide" style={{ color: "var(--text-muted)" }}>
              Frequentist (purchase_rate)
            </div>
            <div className="text-2xl font-semibold tabular">{results.purchase_rate_delta.p_value.toExponential(2)}</div>
            <div className="mt-1 text-xs" style={{ color: "var(--text-secondary)" }}>
              p-value — "could this arise under no effect?" {results.purchase_rate_delta.significant ? "Reject H₀." : "Fail to reject."}
            </div>
          </div>
          <div className="rounded-lg border p-4" style={{ borderColor: "var(--border)" }}>
            <div className="mb-2 text-xs font-semibold uppercase tracking-wide" style={{ color: "var(--text-muted)" }}>
              Bayesian (Beta-Binomial, conversion)
            </div>
            <div className="text-2xl font-semibold tabular" style={{ color: COLORS.good }}>
              {(results.bayesian.prob_treatment_better * 100).toFixed(1)}%
            </div>
            <div className="mt-1 text-xs" style={{ color: "var(--text-secondary)" }}>
              P(treatment &gt; control). Expected lift {results.bayesian.expected_absolute_lift >= 0 ? "+" : ""}
              {results.bayesian.expected_absolute_lift.toFixed(4)} (95% CrI [{results.bayesian.ci_lower.toFixed(4)}, {results.bayesian.ci_upper.toFixed(4)}]).
            </div>
            <div className="mt-2 text-xs tabular" style={{ color: "var(--text-muted)" }}>
              Expected loss — ship treatment {results.bayesian.expected_loss_treatment.toExponential(2)} · ship control {results.bayesian.expected_loss_control.toExponential(2)}
            </div>
          </div>
        </div>
      </Card>

      {selectedId && <LiveStream experimentId={selectedId} />}
    </div>
  );
}
