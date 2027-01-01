import { useEffect, useState } from "react";
import {
  Bar, BarChart, CartesianGrid, Cell, Line, LineChart, ReferenceLine,
  ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { api, type Causal } from "../lib/api";
import { useStore } from "../lib/store";
import { Card, Empty, Stat } from "../components/ui";
import { ChartTooltip, LegendChip } from "../components/charts";
import { NoResults } from "../components/NoResults";
import { COLORS, axisProps, gridProps } from "../lib/theme";

export default function CausalInference() {
  const { selectedId, results } = useStore();
  const [causal, setCausal] = useState<Causal | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!selectedId) return;
    setCausal(null);
    setError(null);
    setLoading(true);
    api.causal(selectedId)
      .then(setCausal)
      .catch((e) => setError((e as Error).message))
      .finally(() => setLoading(false));
  }, [selectedId]);

  if (!results) return <NoResults />;
  if (loading) return <Empty>Estimating DiD &amp; PSM…</Empty>;
  if (error) return <Empty>Causal analysis unavailable: {error}</Empty>;
  if (!causal) return <Empty>Select an experiment to run causal analysis.</Empty>;

  const { did, psm, synthetic_control: scd } = causal;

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
      <Card title="Difference-in-Differences" subtitle="Pre-experiment vs in-experiment revenue; treated = treatment arm">
        <div className="grid grid-cols-3 gap-3">
          <Stat label="ATT" value={`${did.att >= 0 ? "+" : ""}${did.att.toFixed(3)}`} accent={COLORS.treatment} />
          <Stat label="95% CI" value={`[${did.ci_lower.toFixed(2)}, ${did.ci_upper.toFixed(2)}]`} />
          <Stat label="p-value" value={did.p_value.toFixed(3)} />
        </div>
        <p className="mt-3 text-xs" style={{ color: "var(--text-muted)" }}>
          DiD cancels fixed group differences and the shared time trend, isolating the treatment effect.
          Assumes parallel pre-trends.
        </p>
      </Card>

      <Card title="Propensity Score Matching" subtitle="Labelled synthetic observational scenario (known +8 effect)">
        <div className="grid gap-5 lg:grid-cols-2">
          <div className="grid grid-cols-3 gap-3">
            <Stat label="True effect" value={`+${psm.true_effect.toFixed(1)}`} />
            <Stat label="Naive" value={`${psm.naive_estimate >= 0 ? "+" : ""}${psm.naive_estimate.toFixed(2)}`}
              accent={COLORS.critical} sub="confounded" />
            <Stat label="PSM ATT" value={`${psm.att >= 0 ? "+" : ""}${psm.att.toFixed(2)}`}
              accent={COLORS.good} sub={`SE ${psm.att_std_err.toFixed(2)}`} />
          </div>
          <div>
            <div className="mb-2 flex gap-4">
              <LegendChip color={COLORS.baseline} label="before matching" />
              <LegendChip color={COLORS.control} label="after matching" />
            </div>
            <ResponsiveContainer width="100%" height={180}>
              <BarChart data={balance} margin={{ top: 8, right: 12, bottom: 4, left: 4 }} barGap={4}>
                <CartesianGrid {...gridProps} />
                <XAxis dataKey="covariate" {...axisProps} />
                <YAxis {...axisProps} width={44} />
                <ReferenceLine y={0.1} stroke={COLORS.warning} strokeDasharray="4 3"
                  label={{ value: "0.1 target", position: "right", fill: COLORS.muted, fontSize: 10 }} />
                <Tooltip content={<ChartTooltip />} />
                <Bar dataKey="before" name="|SMD| before" radius={[2, 2, 0, 0]} isAnimationActive={false}>
                  {balance.map((_, i) => <Cell key={i} fill={COLORS.baseline} />)}
                </Bar>
                <Bar dataKey="after" name="|SMD| after" radius={[2, 2, 0, 0]} isAnimationActive={false}>
                  {balance.map((_, i) => <Cell key={i} fill={COLORS.control} />)}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
        <p className="mt-3 text-xs" style={{ color: "var(--text-muted)" }}>
          Adoption and outcome share confounders, so the naive comparison is biased upward. Matching on the
          propensity score compares like-for-like, recovering the true effect and shrinking |SMD|.
        </p>
      </Card>

      <Card title="Synthetic Control" subtitle="One treated market vs. a weighted blend of donor markets (known +7 at week 16)">
        <div className="grid gap-5 lg:grid-cols-[320px_1fr]">
          <div className="grid grid-cols-2 gap-3 self-start">
            <Stat label="True effect" value={`+${scd.true_effect.toFixed(1)}`} />
            <Stat label="SC estimate (ATT)" value={`${scd.att >= 0 ? "+" : ""}${scd.att.toFixed(2)}`} accent={COLORS.good} />
            <Stat label="Pre-period RMSE" value={scd.pre_rmse.toFixed(2)} sub="fit credibility" />
            <Stat label="Donors used" value={scd.weights.filter((w) => w > 0.01).length} sub={`of ${scd.weights.length}`} />
          </div>
          <div>
            <div className="mb-2 flex gap-4">
              <LegendChip color={COLORS.treatment} label="treated market" />
              <LegendChip color={COLORS.control} label="synthetic control" />
            </div>
            <ResponsiveContainer width="100%" height={220}>
              <LineChart data={scSeries} margin={{ top: 8, right: 16, bottom: 4, left: 4 }}>
                <CartesianGrid {...gridProps} />
                <XAxis dataKey="week" {...axisProps} label={{ value: "week", position: "insideBottom", offset: -2, fill: COLORS.muted, fontSize: 11 }} />
                <YAxis {...axisProps} width={48} />
                <ReferenceLine x={scd.treatment_start} stroke={COLORS.warning} strokeDasharray="4 3"
                  label={{ value: "intervention", position: "insideTopRight", fill: COLORS.muted, fontSize: 10 }} />
                <Tooltip content={<ChartTooltip />} />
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
