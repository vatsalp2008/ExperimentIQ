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
      <Card title="Cluster randomization" subtitle="Whole groups of users get the change together. Here it does nothing, so a significant result is wrong">
        <div className="grid gap-5 lg:grid-cols-2">
          <div className="rounded-lg border p-4" style={{ borderColor: "var(--border)" }}>
            <div className="mb-1 text-xs font-semibold uppercase tracking-wide" style={{ color: "var(--text-muted)" }}>
              Naive (individual-level)
            </div>
            <div className="flex items-center gap-2">
              <span className="text-2xl font-semibold tabular">p = {cluster.naive_p_value.toExponential(2)}</span>
              <Badge color={naive.color} icon={naive.icon}>{naive.label}</Badge>
            </div>
            <div className="mt-1 text-xs" style={{ color: "var(--text-secondary)" }}>
              Treats every user as independent, although users of one cluster are alike.
            </div>
          </div>
          <div className="rounded-lg border p-4" style={{ borderColor: "var(--border)" }}>
            <div className="mb-1 text-xs font-semibold uppercase tracking-wide" style={{ color: "var(--text-muted)" }}>
              Cluster-level (correct)
            </div>
            <div className="flex items-center gap-2">
              <span className="text-2xl font-semibold tabular">p = {cluster.cluster_p_value.toFixed(3)}</span>
              <Badge color={clustered.color} icon={clustered.icon}>{clustered.label}</Badge>
            </div>
            <div className="mt-1 text-xs" style={{ color: "var(--text-secondary)" }}>
              Compares one average per cluster, and rightly finds no effect.
            </div>
          </div>
        </div>
        <div className="mt-4 grid grid-cols-4 gap-3">
          <Stat label="ICC" value={cluster.icc.toFixed(3)} sub="how alike users of a cluster are" />
          <Stat label="Design effect" value={cluster.design_effect.toFixed(1)} sub="times the variance" />
          <Stat label="Clusters" value={cluster.n_clusters} />
          <Stat label="Users" value={cluster.n_units.toLocaleString()} />
        </div>
        <p className="mt-3 text-xs" style={{ color: "var(--text-muted)" }}>
          Assigning whole clusters keeps users from influencing the other group. But then clusters have to be compared,
          not users: the variance in the naive test is {cluster.design_effect.toFixed(0)} times too small.
        </p>
      </Card>

      <Card title="Spillover detection" subtitle="Does it change what control users do when more of their peers are treated?">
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
          If the line rises or falls, the change also reaches the control group. Then control no longer shows what
          happens without the change, and the measured effect is biased.
        </p>
      </Card>
    </div>
  );
}
