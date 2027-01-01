import { useEffect, useState } from "react";
import {
  CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { api, type LateArrivals, type Results } from "../lib/api";
import { COLORS, axisProps, gridProps, valueAxis } from "../lib/theme";
import { ChartTooltip, LegendChip } from "./charts";
import { Card, Empty, Stat } from "./ui";

const percent = (v: number) => `${v.toFixed(1)}%`;

// Are the numbers complete yet, and equally complete in both groups?
export function LateArrivalsCard({ results }: { results: Results }) {
  const [late, setLate] = useState<LateArrivals | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let current = true;
    api.lateArrivals(results.experiment_id)
      .then((l) => { if (current) { setLate(l); setError(null); } })
      .catch((e: Error) => { if (current) setError(e.message); });
    return () => { current = false; };
  }, [results]);

  const title = "Late arrivals";
  const subtitle = "Events that took more than 24 hours to reach the warehouse";
  if (error) return <Card title={title} subtitle={subtitle}><Empty>Not available: {error}</Empty></Card>;
  if (!late) return <Card title={title} subtitle={subtitle}><Empty>Counting…</Empty></Card>;

  const dates = [...new Set(late.days.map((d) => d.date))];
  const share = (date: string, variant: string) => {
    const day = late.days.find((d) => d.date === date && d.variant === variant);
    return day && day.late_rate * 100;
  };
  const data = dates.map((date, i) => ({
    day: i + 1, control: share(date, "control"), treatment: share(date, "treatment"),
  }));
  const wait = Math.ceil(late.slowest_hours / 24);

  return (
    <Card title={title} subtitle={subtitle}>
      <div className="grid gap-5 lg:grid-cols-[320px_1fr]">
        <div className="grid grid-cols-2 gap-3 self-start">
          {late.groups.map((g) => (
            <Stat key={g.variant} label={`Late in ${g.variant}`} value={percent(g.late_rate * 100)}
              sub={`${g.late_events.toLocaleString()} of ${g.total_events.toLocaleString()}`} />
          ))}
          <Stat label="Slowest event" value={`${Math.round(late.slowest_hours)} h`} sub="to arrive" />
        </div>
        <div>
          <div className="mb-2 flex gap-4">
            <LegendChip color={COLORS.control} label="control" />
            <LegendChip color={COLORS.treatment} label="treatment" />
          </div>
          <ResponsiveContainer width="100%" height={200}>
            <LineChart data={data} margin={{ top: 8, right: 16, bottom: 4, left: 4 }}>
              <CartesianGrid {...gridProps} />
              <XAxis dataKey="day" {...axisProps} label={{ value: "day of the event", position: "insideBottom", offset: -2, fill: COLORS.muted, fontSize: 11 }} />
              <YAxis {...valueAxis(late.days.map((d) => d.late_rate * 100))} tickFormatter={(v: number) => `${v}%`} width={44} />
              <Tooltip content={<ChartTooltip format={percent} unit="day" />} />
              <Line dataKey="control" stroke={COLORS.control} strokeWidth={2} dot={false} isAnimationActive={false} />
              <Line dataKey="treatment" stroke={COLORS.treatment} strokeWidth={2} dot={false} isAnimationActive={false} />
            </LineChart>
          </ResponsiveContainer>
        </div>
      </div>
      <p className="mt-3 text-xs" style={{ color: "var(--text-secondary)" }}>
        Until its last event has arrived, a day's numbers can still change. So wait {wait} {wait === 1 ? "day" : "days"} after
        the experiment ends before the final readout. Both groups should be equally late: if one is slower, early
        readouts make it look worse than it is.
      </p>
    </Card>
  );
}
