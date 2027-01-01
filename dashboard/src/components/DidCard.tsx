import {
  Area, CartesianGrid, ComposedChart, ErrorBar, Line, LineChart, ReferenceLine, ResponsiveContainer,
  Tooltip, XAxis, YAxis,
} from "recharts";
import type { Causal, DidScenario } from "../lib/api";
import {
  COLORS, axisProps, fixed, formatP, gridProps, referenceLine, signed, valueAxis,
} from "../lib/theme";
import { ChartTooltip, LegendChip } from "./charts";
import { Card, Stat } from "./ui";

const interval = (lo: number, hi: number, digits: number) => `[${fixed(lo, digits)}, ${fixed(hi, digits)}]`;
const oneDecimal = (v: number) => fixed(v, 1);

function WeekAxis({ weeks }: { weeks: number[] }) {
  return (
    <XAxis dataKey="period" type="number" domain={[weeks[0], weeks[weeks.length - 1]]} ticks={weeks} interval={0}
      padding={{ left: 8, right: 8 }} {...axisProps}
      label={{ value: "week", position: "insideBottom", offset: -2, fill: COLORS.muted, fontSize: 11 }} />
  );
}

// Between the last week before the launch and the first one after it.
const launchLine = (s: DidScenario) => ({
  ...referenceLine, x: s.launch_week - 0.5,
  label: { value: "launch", position: "insideTopLeft", fill: COLORS.textSecondary, fontSize: 11 } as const,
});

function TrendsChart({ scenario }: { scenario: DidScenario }) {
  // Without the launch, the region would have kept its old distance to the other one.
  const data = scenario.weeks.map((w) => ({ ...w, expected: w.treated - w.gap }));
  return (
    <figure>
      <figcaption className="mb-2 text-xs font-medium" style={{ color: "var(--text-primary)" }}>
        Weekly sales per store
      </figcaption>
      <div className="mb-2 flex flex-wrap gap-x-4 gap-y-1">
        <LegendChip color={COLORS.treatment} label="region with the launch" />
        <LegendChip color={COLORS.treatment} label="the same region, expected without it" dashed />
        <LegendChip color={COLORS.control} label="other region" />
      </div>
      <ResponsiveContainer width="100%" height={240}>
        <LineChart data={data} margin={{ top: 8, right: 12, bottom: 4, left: 4 }}>
          <CartesianGrid {...gridProps} />
          {WeekAxis({ weeks: data.map((d) => d.period) })}
          <YAxis {...valueAxis(data.flatMap((d) => [d.treated, d.control, d.expected]), { zero: false })} width={40} />
          <ReferenceLine {...launchLine(scenario)} />
          <Tooltip content={<ChartTooltip format={oneDecimal} unit="week" />} />
          <Line dataKey="treated" name="with the launch" stroke={COLORS.treatment} strokeWidth={2} dot={false} isAnimationActive={false} />
          <Line dataKey="expected" name="expected without it" stroke={COLORS.treatment} strokeWidth={2} strokeDasharray="4 4" dot={false} isAnimationActive={false} />
          <Line dataKey="control" name="other region" stroke={COLORS.control} strokeWidth={2} dot={false} isAnimationActive={false} />
        </LineChart>
      </ResponsiveContainer>
    </figure>
  );
}

function GapChart({ scenario }: { scenario: DidScenario }) {
  const data = scenario.weeks.map((w) => ({
    ...w, interval: [w.ci_lower, w.ci_upper], error: [w.gap - w.ci_lower, w.ci_upper - w.gap],
  }));
  const last = data[data.length - 1].period;
  return (
    <figure>
      <figcaption className="mb-2 text-xs font-medium" style={{ color: "var(--text-primary)" }}>
        How much further apart the regions are than before the launch
      </figcaption>
      <div className="mb-2 flex flex-wrap gap-x-4 gap-y-1">
        <LegendChip color={COLORS.treatment} label="gap with its 95% interval" />
        <LegendChip color={COLORS.textSecondary} label="average after the launch: the DiD estimate" dashed />
      </div>
      <ResponsiveContainer width="100%" height={240}>
        <ComposedChart data={data} margin={{ top: 8, right: 44, bottom: 4, left: 4 }}>
          <CartesianGrid {...gridProps} />
          {WeekAxis({ weeks: data.map((d) => d.period) })}
          <YAxis {...valueAxis(data.flatMap((d) => d.interval))} width={40} />
          <ReferenceLine y={0} stroke={COLORS.baseline} />
          <ReferenceLine {...launchLine(scenario)} />
          <ReferenceLine {...referenceLine}
            segment={[{ x: scenario.launch_week, y: scenario.att }, { x: last, y: scenario.att }]}
            label={{ value: signed(scenario.att, 1), position: "right", offset: 12, fill: COLORS.textSecondary, fontSize: 11 }} />
          <Tooltip content={<ChartTooltip format={oneDecimal} unit="week" />} />
          <Line dataKey="gap" name="gap" stroke="none" isAnimationActive={false}
            dot={{ r: 4, fill: COLORS.treatment, stroke: COLORS.surface, strokeWidth: 2 }}
            activeDot={{ r: 5, fill: COLORS.treatment, stroke: COLORS.surface, strokeWidth: 2 }}>
            <ErrorBar dataKey="error" width={0} strokeWidth={2} stroke={COLORS.treatment} opacity={0.45} isAnimationActive={false} />
          </Line>
          {/* Not drawn: it puts the interval in the tooltip. */}
          <Area dataKey="interval" name="95% interval" stroke="none" fill={COLORS.treatment} fillOpacity={0}
            activeDot={false} isAnimationActive={false} />
        </ComposedChart>
      </ResponsiveContainer>
    </figure>
  );
}

// For a change that could not be randomized: compare how two groups moved.
export function DidCard({ causal, experiment }: { causal: Causal; experiment: string }) {
  const { did, did_scenario: s } = causal;
  return (
    <Card title="Difference-in-Differences"
      subtitle={`A change launched in one of two regions, ${s.n_stores} stores in each. Simulated, so the true effect is known.`}>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="True effect" value={signed(s.true_effect, 1)} />
        <Stat label="After vs before" value={signed(s.after_vs_before, 1)} sub="includes growth both regions had" />
        <Stat label="Region vs region" value={signed(s.region_vs_region, 1)} sub="includes their old difference" />
        <Stat label="DiD estimate" value={signed(s.att, 1)} sub={`95% CI ${interval(s.ci_lower, s.ci_upper, 1)}`} />
      </div>

      <div className="mt-5 grid gap-6 lg:grid-cols-2">
        <TrendsChart scenario={s} />
        <GapChart scenario={s} />
      </div>
      <p className="mt-3 text-xs" style={{ color: "var(--text-secondary)" }}>
        DiD assumes that both regions would have moved in parallel without the launch. Before it they did: the gap stays
        around zero, and a test finds {s.parallel_trends_p < 0.05 ? "a" : "no"} difference in trend
        (p = {formatP(s.parallel_trends_p)}). That supports the assumption but can't prove it.
      </p>

      <div className="mt-4 border-t pt-4" style={{ borderColor: "var(--border)" }}>
        <p className="text-xs" style={{ color: "var(--text-secondary)" }}>
          <b className="font-medium" style={{ color: "var(--text-primary)" }}>On {experiment}:</b> revenue per user
          before and during the experiment gives <span className="tabular" style={{ color: "var(--text-primary)" }}>
            {signed(did.att, 2)}, 95% CI {interval(did.ci_lower, did.ci_upper, 2)}</span> (p = {formatP(did.p_value)}).
          Its users were randomized, so CUPED on the Live Results tab is the better tool. DiD subtracts all past
          spending, CUPED only as much as it predicts.
        </p>
      </div>
    </Card>
  );
}
