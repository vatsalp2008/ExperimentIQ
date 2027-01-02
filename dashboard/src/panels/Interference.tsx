import { useEffect, useState } from "react";
import {
  CartesianGrid, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis,
} from "recharts";
import { api, type Interference } from "../lib/api";
import { Badge, Card, Empty, Stat } from "../components/ui";
import { ChartTooltip, LegendChip } from "../components/charts";
import { CHECKS, COLORS, axisProps, gridProps } from "../lib/theme";

// The cluster data has no real effect in it, so a significant result is the wrong answer.
const answer = (p: number) =>
  p < 0.05
    ? { ...CHECKS.fail, label: "false positive" }
    : { ...CHECKS.pass, label: "not significant" };

export default function InterferencePanel() {
  const [data, setData] = useState<Interference | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.interference().then(setData).catch((e) => setError((e as Error).message));
  }, []);

  if (error) return <Empty>Interference analysis unavailable: {error}</Empty>;
  if (!data) return <Empty>Running interference analysis…</Empty>;

  const { cluster, spillover } = data;
  const naive = answer(cluster.naive_p_value);
  const clustered = answer(cluster.cluster_p_value);

  const fitLine = [
    { exposure: 0, outcome: spillover.intercept },
    { exposure: 1, outcome: spillover.intercept + spillover.slope },
  ];

  return (
    <div className="flex flex-col gap-5">
      <Card title="Cluster randomization" subtitle="Null effect, cluster-randomized data — why you must analyze at the cluster level">
        <div className="grid gap-5 lg:grid-cols-2">
          <div className="rounded-lg border p-4" style={{ borderColor: "var(--border)" }}>
            <div className="mb-1 text-xs font-semibold uppercase tracking-wide" style={{ color: "var(--text-muted)" }}>
              Naive (individual-level)
            </div>
            <div className="flex items-center gap-2">
              <span className="text-2xl font-semibold tabular">{cluster.naive_p_value.toExponential(2)}</span>
              <Badge color={naive.color} icon={naive.icon}>{naive.label}</Badge>
            </div>
            <div className="mt-1 text-xs" style={{ color: "var(--text-secondary)" }}>
              Treats correlated within-cluster users as independent → understates SE → false positive.
            </div>
          </div>
          <div className="rounded-lg border p-4" style={{ borderColor: "var(--border)" }}>
            <div className="mb-1 text-xs font-semibold uppercase tracking-wide" style={{ color: "var(--text-muted)" }}>
              Cluster-level (correct)
            </div>
            <div className="flex items-center gap-2">
              <span className="text-2xl font-semibold tabular">{cluster.cluster_p_value.toFixed(3)}</span>
              <Badge color={clustered.color} icon={clustered.icon}>{clustered.label}</Badge>
            </div>
            <div className="mt-1 text-xs" style={{ color: "var(--text-secondary)" }}>
              One observation per cluster → correctly finds no effect (there is none).
            </div>
          </div>
        </div>
        <div className="mt-4 grid grid-cols-4 gap-3">
          <Stat label="ICC" value={cluster.icc.toFixed(3)} sub="intra-cluster corr." />
          <Stat label="Design effect" value={cluster.design_effect.toFixed(1)} sub="variance inflation" />
          <Stat label="Clusters" value={cluster.n_clusters} />
          <Stat label="Units" value={cluster.n_units.toLocaleString()} />
        </div>
        <p className="mt-3 text-xs" style={{ color: "var(--text-muted)" }}>
          With ICC {cluster.icc.toFixed(2)}, each cluster's users carry ~{cluster.design_effect.toFixed(0)}× less
          independent information than the naive test assumes. Randomize clusters to contain spillover; analyze
          clusters to keep the false-positive rate honest.
        </p>
      </Card>

      <Card title="Spillover detection" subtitle="Do control users' outcomes depend on their exposure to treated peers?">
        <div className="mb-3 flex items-center gap-3">
          <Badge color={spillover.is_present ? COLORS.critical : COLORS.good} icon={spillover.is_present ? "×" : "✓"}>
            {spillover.is_present ? "interference present" : "no spillover"}
          </Badge>
          <span className="text-xs tabular" style={{ color: "var(--text-secondary)" }}>
            slope {spillover.slope.toFixed(2)} · r {spillover.correlation.toFixed(2)} · p {spillover.p_value.toExponential(2)}
          </span>
        </div>
        <div className="mb-2 flex gap-4">
          <LegendChip color={COLORS.control} label="control users" />
          <LegendChip color={COLORS.treatment} label="fitted spillover" />
        </div>
        <ResponsiveContainer width="100%" height={260}>
          <ScatterChart margin={{ top: 8, right: 16, bottom: 16, left: 4 }}>
            <CartesianGrid {...gridProps} />
            <XAxis type="number" dataKey="exposure" domain={[0, 1]} {...axisProps}
              label={{ value: "fraction of peers treated", position: "insideBottom", offset: -8, fill: COLORS.muted, fontSize: 11 }} />
            <YAxis type="number" dataKey="outcome" {...axisProps} width={48} />
            <Tooltip content={<ChartTooltip />} cursor={{ strokeDasharray: "3 3" }} />
            <Scatter data={spillover.points} fill={COLORS.control} fillOpacity={0.5} isAnimationActive={false} />
            <Scatter data={fitLine} line={{ stroke: COLORS.treatment, strokeWidth: 2 }}
              shape={() => <g />} isAnimationActive={false} />
          </ScatterChart>
        </ResponsiveContainer>
        <p className="mt-1 text-xs" style={{ color: "var(--text-muted)" }}>
          A non-zero slope means treatment is leaking into the control arm — the control group is no longer a clean
          counterfactual, so the headline effect is biased.
        </p>
      </Card>
    </div>
  );
}
