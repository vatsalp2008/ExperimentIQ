import {
  CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { useStore } from "../lib/store";
import { Badge, Card, Empty, Stat } from "../components/ui";
import { ChartTooltip, LegendChip } from "../components/charts";
import { COLORS, axisProps, gridProps } from "../lib/theme";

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
        <Stat label="p-value" value={srm.p_value.toFixed(3)} accent={color} />
      </div>
    </Card>
  );
}

function NoveltyCard() {
  const results = useStore((s) => s.results);
  if (!results?.novelty) return null;
  const n = results.novelty;
  const metric = results.metrics.find((m) => m.name === n.metric);
  const data = n.effect_by_week.map((e, i) => ({ week: `wk ${i}`, effect: e }));
  const size = n.decay_ratio === null ? "effect gone" : `${n.decay_ratio.toFixed(2)}×`;
  const badge = {
    none: { color: COLORS.good, icon: "✓", label: "stable" },
    possible: { color: COLORS.warning, icon: "!", label: `possible (${size})` },
    present: { color: COLORS.critical, icon: "×", label: `novelty present (${size})` },
  }[n.status];
  return (
    <Card title="Novelty effect" subtitle={`Effect on ${metric?.label.toLowerCase() ?? n.metric}, week by week. Does it fade?`}>
      <div className="mb-3 flex items-center gap-2">
        <Badge color={badge.color} icon={badge.icon}>{badge.label}</Badge>
        <span className="text-xs" style={{ color: "var(--text-muted)" }}>
          {n.status === "present" && `still fading — run at least ${n.recommended_min_duration_days} days`}
          {n.status === "possible" && `the drop could be noise${n.p_value === null ? "" : ` (p = ${n.p_value.toFixed(2)})`}`}
        </span>
      </div>
      <ResponsiveContainer width="100%" height={200}>
        <LineChart data={data} margin={{ top: 8, right: 16, bottom: 4, left: 4 }}>
          <CartesianGrid {...gridProps} />
          <XAxis dataKey="week" {...axisProps} />
          <YAxis {...axisProps} width={64} />
          <ReferenceLine y={n.stabilised_effect} stroke={COLORS.baseline} strokeDasharray="4 3"
            label={{ value: "stabilised", position: "insideTopRight", fill: COLORS.muted, fontSize: 10 }} />
          <Tooltip content={<ChartTooltip />} />
          <Line type="monotone" dataKey="effect" name="treatment effect" stroke={COLORS.treatment} strokeWidth={2} dot={{ r: 4 }} isAnimationActive={false} />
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
  const data = [...byDate.values()].map((r, i) => ({ ...r, day: i }));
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
          <YAxis {...axisProps} width={56} />
          <Tooltip content={<ChartTooltip />} />
          <Line type="monotone" dataKey="control" stroke={COLORS.control} strokeWidth={2} dot={false} isAnimationActive={false} />
          <Line type="monotone" dataKey="treatment" stroke={COLORS.treatment} strokeWidth={2} dot={false} isAnimationActive={false} />
        </LineChart>
      </ResponsiveContainer>
    </Card>
  );
}

export default function Diagnostics() {
  const results = useStore((s) => s.results);
  if (!results) return <Empty>No results yet — select an experiment with data.</Empty>;
  return (
    <div className="flex flex-col gap-5">
      <SRMCard />
      <div className="grid gap-5 lg:grid-cols-2">
        <NoveltyCard />
        <BalanceCard />
      </div>
    </div>
  );
}
