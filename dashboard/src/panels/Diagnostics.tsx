import {
  CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { useStore } from "../lib/store";
import { Badge, Card, Stat } from "../components/ui";
import { ChartTooltip, LegendChip } from "../components/charts";
import { LateArrivalsCard } from "../components/LateArrivalsCard";
import { NoResults } from "../components/NoResults";
import { COLORS, axisProps, gridProps, referenceLine, rounded, valueAxis } from "../lib/theme";

function SRMCard() {
  const results = useStore((s) => s.results);
  if (!results) return null;
  const { srm } = results;
  const color = srm.is_srm ? COLORS.critical : COLORS.good;
  return (
    <Card title="Sample Ratio Mismatch" subtitle="Mandatory pre-check — a fail invalidates the experiment">
      <div className="mb-3">
        <Badge color={color} icon={srm.is_srm ? "×" : "✓"}>
          {srm.is_srm ? "SRM DETECTED — results invalid" : "Passed — arms comparable"}
        </Badge>
      </div>
      <div className="grid grid-cols-3 gap-3">
        <Stat label="Observed split" value={srm.observed_split.toFixed(4)} sub={`expected ${srm.expected_split.toFixed(2)}`} />
        <Stat label="χ²" value={srm.chi2_stat.toFixed(2)} />
        <Stat label="p-value" value={srm.p_value.toFixed(3)} />
      </div>
    </Card>
  );
}

function NoveltyCard() {
  const results = useStore((s) => s.results);
  if (!results?.novelty) return null;
  const n = results.novelty;
  const metric = results.metrics[0];   // the check is about the primary one
  const data = n.effect_by_week.map((effect, i) => ({ week: i + 1, effect }));
  const size = n.decay_ratio === null ? "effect gone" : `${n.decay_ratio.toFixed(2)}×`;
  const badge = {
    none: { color: COLORS.good, icon: "✓", label: "stable" },
    possible: { color: COLORS.warning, icon: "!", label: `possible (${size})` },
    present: { color: COLORS.critical, icon: "×", label: `novelty present (${size})` },
  }[n.status];
  return (
    <Card title="Novelty effect" subtitle={`Effect on ${metric.label.toLowerCase()}${metric.unit && ` in ${metric.unit}`}, week by week. Does it fade?`}>
      <div className="mb-3 flex items-center gap-2">
        <Badge color={badge.color} icon={badge.icon}>{badge.label}</Badge>
        <span className="text-xs" style={{ color: "var(--text-muted)" }}>
          {n.status === "present" && `still fading — run at least ${n.recommended_min_duration_days} days`}
          {n.status === "possible" && `the drop could be noise${n.p_value === null ? "" : ` (p = ${n.p_value.toFixed(2)})`}`}
        </span>
      </div>
      <div className="mb-2 flex flex-wrap gap-x-4 gap-y-1">
        <LegendChip color={COLORS.treatment} label="effect in that week" />
        <LegendChip color={COLORS.textSecondary} label="average of the later half" dashed />
      </div>
      <ResponsiveContainer width="100%" height={220}>
        <LineChart data={data} margin={{ top: 8, right: 52, bottom: 4, left: 4 }}>
          <CartesianGrid {...gridProps} />
          <XAxis dataKey="week" {...axisProps} label={{ value: "week", position: "insideBottom", offset: -2, fill: COLORS.muted, fontSize: 11 }} />
          <YAxis {...valueAxis([...n.effect_by_week, n.stabilized_effect])} width={52} />
          <ReferenceLine y={0} stroke={COLORS.baseline} />
          <ReferenceLine y={n.stabilized_effect} {...referenceLine}
            label={{ value: rounded(n.stabilized_effect), position: "right", offset: 10, fill: COLORS.textSecondary, fontSize: 11 }} />
          <Tooltip content={<ChartTooltip unit="week" />} />
          <Line dataKey="effect" name="effect" stroke={COLORS.treatment} strokeWidth={2}
            dot={{ r: 4, fill: COLORS.treatment, stroke: COLORS.surface, strokeWidth: 2 }} isAnimationActive={false} />
        </LineChart>
      </ResponsiveContainer>
    </Card>
  );
}

function BalanceCard() {
  const timeseries = useStore((s) => s.timeseries);
  if (!timeseries.length) return null;
  // Pivot daily active users per variant into one row per date.
  const byDate = new Map<string, { date: string; control?: number; treatment?: number }>();
  for (const p of timeseries) {
    const row = byDate.get(p.event_date) ?? { date: p.event_date };
    row[p.variant as "control" | "treatment"] = p.active_users;
    byDate.set(p.event_date, row);
  }
  const data = [...byDate.values()].map((r, i) => ({ ...r, day: i + 1 }));
  return (
    <Card title="Assignment balance over time" subtitle="Daily active users per variant — should track together">
      <div className="mb-2 flex gap-4">
        <LegendChip color={COLORS.control} label="control" />
        <LegendChip color={COLORS.treatment} label="treatment" />
      </div>
      <ResponsiveContainer width="100%" height={220}>
        <LineChart data={data} margin={{ top: 8, right: 16, bottom: 4, left: 4 }}>
          <CartesianGrid {...gridProps} />
          <XAxis dataKey="day" {...axisProps} label={{ value: "day", position: "insideBottom", offset: -2, fill: COLORS.muted, fontSize: 11 }} />
          <YAxis {...valueAxis(timeseries.map((p) => p.active_users))} width={56} />
          <Tooltip content={<ChartTooltip unit="day" />} />
          <Line dataKey="control" stroke={COLORS.control} strokeWidth={2} dot={false} isAnimationActive={false} />
          <Line dataKey="treatment" stroke={COLORS.treatment} strokeWidth={2} dot={false} isAnimationActive={false} />
        </LineChart>
      </ResponsiveContainer>
    </Card>
  );
}

export default function Diagnostics() {
  const results = useStore((s) => s.results);
  if (!results) return <NoResults />;
  return (
    <div className="flex flex-col gap-5">
      <SRMCard />
      <div className="grid gap-5 lg:grid-cols-2">
        <NoveltyCard />
        <BalanceCard />
      </div>
      <LateArrivalsCard results={results} />
    </div>
  );
}
