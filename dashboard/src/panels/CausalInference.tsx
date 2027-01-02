import { useEffect, useState } from "react";
import {
  Bar, BarChart, CartesianGrid, LabelList, Line, LineChart, ReferenceLine,
  ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { api, type Causal, type Results } from "../lib/api";
import { useStore } from "../lib/store";
import { Card, Empty, Stat } from "../components/ui";
import { ChartTooltip, LegendChip } from "../components/charts";
import { DidCard } from "../components/DidCard";
import { NoResults } from "../components/NoResults";
import { COLORS, axisProps, fixed, gridProps, interval, referenceLine, signed, valueAxis } from "../lib/theme";

const valueLabel = {
  position: "top", fill: COLORS.textSecondary, fontSize: 11,
  formatter: (v: unknown) => Number(v).toFixed(2),
} as const;

export default function CausalInference() {
  const results = useStore((s) => s.results);
  return results ? <Estimates results={results} /> : <NoResults />;
}

function Estimates({ results }: { results: Results }) {
  const experiments = useStore((s) => s.experiments);
  const [causal, setCausal] = useState<Causal | null>(null);
  const [error, setError] = useState<string | null>(null);

  // `results` is a new object after every new build, so this keeps up with them.
  useEffect(() => {
    let current = true;
    api.causal(results.experiment_id)
      .then((c) => { if (current) { setCausal(c); setError(null); } })
      .catch((e: Error) => { if (current) setError(e.message); });
    return () => { current = false; };
  }, [results]);

  if (error) return <Empty>Causal analysis unavailable: {error}</Empty>;
  if (!causal) return <Empty>Estimating DiD &amp; PSM…</Empty>;

  const { psm, synthetic_control: scd } = causal;
  const name = experiments.find((e) => e.experiment_id === results.experiment_id)?.name ?? "this experiment";

  // SMD |before| vs |after| per covariate — matching should shrink imbalance.
  const balance = Object.keys(psm.smd_before).map((k) => ({
    covariate: k,
    before: Math.abs(psm.smd_before[k]),
    after: Math.abs(psm.smd_after[k]),
  }));

  const scSeries = scd.weeks.map((w, i) => ({
    week: w,
    treated: scd.treated[i],
    synthetic: scd.synthetic[i],
  }));

  return (
    <div className="flex flex-col gap-5">
      <DidCard causal={causal} experiment={name} />

      <Card title="Propensity Score Matching" subtitle="People chose for themselves whether to use a feature. Simulated, so its true effect on spending is known.">
        <div className="grid gap-5 lg:grid-cols-2">
          <div className="grid grid-cols-3 gap-3 self-start">
            <Stat label="True effect" value={signed(psm.true_effect, 1)} />
            <Stat label="Users vs others" value={signed(psm.naive_estimate, 2)} sub="they spend more anyway" />
            <Stat label="PSM estimate" value={signed(psm.att, 2)} sub={`95% CI ${interval(psm.ci_lower, psm.ci_upper, 1)}`} />
          </div>
          <figure>
            <figcaption className="mb-2 text-xs font-medium" style={{ color: "var(--text-primary)" }}>
              How far apart the groups are (standardized mean difference)
            </figcaption>
            <div className="mb-2 flex gap-4">
              <LegendChip color={COLORS.baseline} label="before matching" />
              <LegendChip color={COLORS.control} label="after matching" />
            </div>
            <ResponsiveContainer width="100%" height={220}>
              <BarChart data={balance} margin={{ top: 16, right: 64, bottom: 4, left: 4 }} barGap={2} barSize={24}>
                <CartesianGrid {...gridProps} />
                <XAxis dataKey="covariate" {...axisProps} />
                <YAxis {...valueAxis(balance.flatMap((b) => [b.before, b.after]))} width={44} />
                <ReferenceLine y={0.1} {...referenceLine}
                  label={{ value: "0.1 target", position: "right", fill: COLORS.textSecondary, fontSize: 11 }} />
                <Tooltip content={<ChartTooltip />} cursor={{ fill: COLORS.gridline, fillOpacity: 0.4 }} />
                <Bar dataKey="before" name="before matching" fill={COLORS.baseline} radius={[4, 4, 0, 0]} isAnimationActive={false}>
                  <LabelList dataKey="before" {...valueLabel} />
                </Bar>
                <Bar dataKey="after" name="after matching" fill={COLORS.control} radius={[4, 4, 0, 0]} isAnimationActive={false}>
                  <LabelList dataKey="after" {...valueLabel} />
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </figure>
        </div>
        <p className="mt-3 text-xs" style={{ color: "var(--text-muted)" }}>
          People who order and visit more choose the feature more often, and would spend more without it too.
          Matching compares each of them with somebody who was just as likely to choose it. Differences that
          nobody measured stay in the result.
        </p>
      </Card>

      <Card title="Synthetic Control" subtitle="One treated market vs. a weighted blend of donor markets (known +7 at week 16)">
        <div className="grid gap-5 lg:grid-cols-[320px_1fr]">
          <div className="grid grid-cols-2 gap-3 self-start">
            <Stat label="True effect" value={signed(scd.true_effect, 1)} />
            <Stat label="SC estimate (ATT)" value={signed(scd.att, 2)} />
            <Stat label="Pre-period RMSE" value={scd.pre_rmse.toFixed(2)} sub="fit credibility" />
            <Stat label="Donors used" value={scd.weights.filter((w) => w > 0.01).length} sub={`of ${scd.weights.length}`} />
          </div>
          <div>
            <div className="mb-2 flex gap-4">
              <LegendChip color={COLORS.treatment} label="treated market" />
              <LegendChip color={COLORS.control} label="synthetic control" dashed />
            </div>
            <ResponsiveContainer width="100%" height={220}>
              <LineChart data={scSeries} margin={{ top: 8, right: 16, bottom: 4, left: 4 }}>
                <CartesianGrid {...gridProps} />
                <XAxis dataKey="week" {...axisProps} label={{ value: "week", position: "insideBottom", offset: -2, fill: COLORS.muted, fontSize: 11 }} />
                <YAxis {...valueAxis([...scd.treated, ...scd.synthetic], { zero: false })} width={48} />
                <ReferenceLine x={scd.treatment_start} {...referenceLine}
                  label={{ value: "intervention", position: "insideTopRight", fill: COLORS.textSecondary, fontSize: 11 }} />
                <Tooltip content={<ChartTooltip format={(v) => fixed(v, 1)} unit="week" />} />
                <Line type="monotone" dataKey="treated" stroke={COLORS.treatment} strokeWidth={2} dot={false} isAnimationActive={false} />
                <Line type="monotone" dataKey="synthetic" stroke={COLORS.control} strokeWidth={2} strokeDasharray="5 3" dot={false} isAnimationActive={false} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </div>
        <p className="mt-3 text-xs" style={{ color: "var(--text-muted)" }}>
          The synthetic control tracks the treated market before the intervention (low pre-RMSE), then the two
          diverge by the treatment effect. More robust than DiD when no single control has parallel trends.
        </p>
      </Card>
    </div>
  );
}
