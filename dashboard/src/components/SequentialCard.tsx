import { useEffect, useState } from "react";
import {
  CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { api, type Results, type Sequential } from "../lib/api";
import {
  COLORS, SMALLEST_P, axisProps, formatTinyP, gridProps, referenceLine,
} from "../lib/theme";
import { ChartTooltip, LegendChip } from "./charts";
import { Card, Empty } from "./ui";

// The bound only counts on the days of a planned look, so both lines are marked there.
interface DotProps {
  cx?: number;
  cy?: number;
  payload?: { bound?: number; crossed?: boolean };
}

// Filled once the p-value is below the bound.
function LookDot({ cx, cy, payload }: DotProps) {
  if (payload?.bound === undefined) return null;
  return (
    <circle cx={cx} cy={cy} r={4.5} strokeWidth={2}
      fill={payload.crossed ? COLORS.treatment : COLORS.surface}
      stroke={payload.crossed ? COLORS.surface : COLORS.treatment} />
  );
}

function BoundMark({ cx = 0, cy = 0, payload }: DotProps) {
  if (payload?.bound === undefined) return null;
  return <rect x={cx - 7} y={cy - 1.25} width={14} height={2.5} rx={1} fill={COLORS.textSecondary} />;
}

// When could the experiment have been stopped? The primary metric's p-value after
// every day, against the stricter bounds that make looking early safe.
export function SequentialCard({ results }: { results: Results }) {
  const [seq, setSeq] = useState<Sequential | null>(null);
  const [error, setError] = useState<string | null>(null);

  // `results` is a new object after a switch or a reload, so this keeps up with both.
  useEffect(() => {
    let current = true;
    api.sequential(results.experiment_id)
      .then((s) => { if (current) { setSeq(s); setError(null); } })
      .catch((e: Error) => { if (current) setError(e.message); });
    return () => { current = false; };
  }, [results]);

  const metric = results.metrics[0].label;
  const title = "Sequential testing";
  if (error) return <Card title={title}><Empty>Not available: {error}</Empty></Card>;
  if (!seq) return <Card title={title}><Empty>Testing every day…</Empty></Card>;

  // A log scale has no zero, so anything tinier sits on the bottom edge.
  const onScale = (p: number) => Math.max(p, SMALLEST_P);
  const data = seq.days.map((d) => {
    const look = seq.looks.find((l) => l.day === d.day);
    return {
      day: d.day, p: onScale(d.p_value), alwaysValid: onScale(d.always_valid_p),
      bound: look?.boundary, crossed: look?.crossed,
    };
  });

  return (
    <Card title={title} subtitle={`${metric}, tested again after every day with all the data so far`}>
      <div className="grid gap-5 lg:grid-cols-[1fr_300px]">
        <div>
          <div className="mb-2 flex flex-wrap gap-x-4 gap-y-1">
            <LegendChip color={COLORS.treatment} label="p-value" />
            <LegendChip color={COLORS.third} label="always-valid p-value" />
            <LegendChip color={COLORS.textSecondary} label="O'Brien-Fleming bound: stop if a planned look is below it" dashed />
          </div>
          <ResponsiveContainer width="100%" height={260}>
            <LineChart data={data} margin={{ top: 8, right: 44, bottom: 4, left: 4 }}>
              <CartesianGrid {...gridProps} />
              <XAxis dataKey="day" {...axisProps} label={{ value: "day", position: "insideBottom", offset: -2, fill: COLORS.muted, fontSize: 11 }} />
              <YAxis {...axisProps} width={64} scale="log" domain={[SMALLEST_P, 1.5]} allowDataOverflow interval={0}
                ticks={[1, 0.1, 0.01, 0.001, 0.0001, 0.00001]} tickFormatter={(p: number) => p.toFixed(Math.round(-Math.log10(p)))} />
              <ReferenceLine y={seq.alpha} stroke={COLORS.baseline}
                label={{ value: String(seq.alpha), position: "right", offset: 12, fill: COLORS.textSecondary, fontSize: 11 }} />
              <Tooltip content={<ChartTooltip format={formatTinyP} unit="day" />} />
              <Line dataKey="bound" name="bound" {...referenceLine} connectNulls
                dot={<BoundMark />} activeDot={false} isAnimationActive={false} />
              <Line dataKey="alwaysValid" name="always-valid p" stroke={COLORS.third} strokeWidth={2}
                dot={false} isAnimationActive={false} />
              <Line dataKey="p" name="p-value" stroke={COLORS.treatment} strokeWidth={2}
                dot={<LookDot />} isAnimationActive={false} />
            </LineChart>
          </ResponsiveContainer>
        </div>

        <table className="w-full self-start border-collapse text-xs tabular">
          <caption className="mb-2 text-left" style={{ color: "var(--text-muted)" }}>
            The {seq.looks.length} planned looks
          </caption>
          <thead>
            <tr className="border-b text-right" style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}>
              <th className="pb-1 text-left font-normal">Day</th>
              <th className="pb-1 font-normal">p-value</th>
              <th className="pb-1 font-normal">stop below</th>
              <th className="pb-1 pl-3 text-left font-normal">Result</th>
            </tr>
          </thead>
          <tbody style={{ color: "var(--text-primary)" }}>
            {seq.looks.map((l) => (
              <tr key={l.day} className="text-right">
                <td className="py-1 text-left">{l.day}</td>
                <td className="py-1">{l.p_value === null ? "–" : formatTinyP(l.p_value)}</td>
                <td className="py-1">{formatTinyP(l.boundary)}</td>
                <td className="whitespace-nowrap py-1 pl-3 text-left">
                  {l.p_value === null ? "to come" : l.crossed
                    ? <><span style={{ color: COLORS.good }} aria-hidden>✓</span> can stop</>
                    : "go on"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <ul className="mt-4 flex flex-col gap-1 border-t pt-3 text-xs"
        style={{ borderColor: "var(--border)", color: "var(--text-secondary)" }}>
        <li>
          <b className="font-medium" style={{ color: "var(--text-primary)" }}>Checking daily for p &lt; {seq.alpha}</b>{" "}
          {seq.peeking_stop === null ? "would not have stopped this one" : `would have stopped on day ${seq.peeking_stop}`}.
          Don't: over three weeks that rule finds a false win in about 1 of 4 experiments that have no effect.
        </li>
        <li>
          <b className="font-medium" style={{ color: "var(--text-primary)" }}>The planned looks</b> keep false wins to{" "}
          {seq.alpha * 100}%. {seq.planned_stop !== null
            ? `The first that allows stopping is on day ${seq.planned_stop}.`
            : seq.looks.some((l) => l.p_value === null)
              ? "None so far allows stopping." : "None of them found a clear change."}
        </li>
        <li>
          <b className="font-medium" style={{ color: "var(--text-primary)" }}>The always-valid p-value</b> can be checked on
          any day. It {seq.always_valid_stop === null
            ? `has not been below ${seq.alpha}.` : `is first below ${seq.alpha} on day ${seq.always_valid_stop}.`}
        </li>
      </ul>
    </Card>
  );
}
