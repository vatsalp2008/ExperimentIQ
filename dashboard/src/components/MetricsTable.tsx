import { Fragment } from "react";
import type { MetricResult, MetricRole, TestResult } from "../lib/api";
import { Badge } from "./ui";
import { CHANGES, COLORS, fixed, formatP, signed, ticksFor } from "../lib/theme";

const GROUPS: { role: MetricRole; title: string; note: string }[] = [
  { role: "primary", title: "Primary metric", note: "decides the verdict" },
  { role: "guardrail", title: "Guardrails", note: "must not get worse; p-values Bonferroni-corrected" },
  { role: "secondary", title: "Other metrics", note: "for information; p-values Benjamini-Hochberg-corrected" },
];

interface Scale { ticks: number[]; pos: (v: number) => string }

const METHODS: Record<string, string> = {
  welch_t_test: "mean, CUPED-adjusted",
  delta_method_ratio: "ratio, delta method",
  quantile_test: "percentile of all page loads",
};

const INSET = 8;   // % of the plot kept free at each end, so end labels have room

// One scale for every row. Metrics have different units, so the intervals are
// drawn as a change relative to control; that is what makes them comparable.
function sharedScale(rows: { lo: number; hi: number }[]): Scale {
  const ticks = ticksFor(Math.min(0, ...rows.map((r) => r.lo)), Math.max(0, ...rows.map((r) => r.hi)));
  const min = ticks[0];
  const span = ticks[ticks.length - 1] - min;
  return { ticks, pos: (v) => `${INSET + ((v - min) / span) * (100 - 2 * INSET)}%` };
}

const relative = (t: TestResult, baseline: number) => ({
  est: t.estimate / baseline, lo: t.ci_lower / baseline, hi: t.ci_upper / baseline,
});

function Interval({ test, baseline, scale, color }: {
  test: TestResult; baseline: number; scale: Scale; color: string;
}) {
  const { est, lo, hi } = relative(test, baseline);
  const pct = (v: number) => `${signed(v * 100, 1)}%`;
  return (
    <div className="absolute inset-0" title={`${pct(est)}, 95% CI ${pct(lo)} to ${pct(hi)}`}>
      {scale.ticks.map((t) => (
        <div key={t} className="absolute inset-y-0 w-px"
          style={{ left: scale.pos(t), background: Math.abs(t) < 1e-9 ? COLORS.muted : COLORS.gridline }} />
      ))}
      <div className="absolute top-1/2 h-1 -translate-y-1/2 rounded-full"
        style={{ left: scale.pos(lo), width: `calc(${scale.pos(hi)} - ${scale.pos(lo)})`, background: color, opacity: 0.4 }} />
      <div className="absolute top-1/2 h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full"
        style={{ left: scale.pos(est), background: color, boxShadow: "0 0 0 2px var(--surface-1)" }} />
    </div>
  );
}

const cell = "py-2 pr-4 text-right text-sm tabular";
const sub = "text-xs";
const muted = { color: "var(--text-muted)" };

const withUnit = (text: string, { unit }: MetricResult) => (unit ? `${text} ${unit}` : text);

function Difference({ metric, test }: { metric: MetricResult; test: TestResult }) {
  return (
    <>
      <div>{withUnit(signed(test.estimate, metric.decimals), metric)}</div>
      <div className={sub} style={muted}>
        {fixed(test.ci_lower, metric.decimals)} to {fixed(test.ci_upper, metric.decimals)}
      </div>
    </>
  );
}

// Every metric the experiment was tested on, grouped by what it is for.
// `compareRaw` adds the result without CUPED under each adjusted metric.
export function MetricsTable({ metrics, compareRaw }: { metrics: MetricResult[]; compareRaw: boolean }) {
  const scale = sharedScale(metrics.flatMap((m) => m.baseline === 0 ? [] : [
    relative(m.test, m.baseline),
    ...(compareRaw && m.unadjusted ? [relative(m.unadjusted, m.baseline)] : []),
  ]));

  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[820px] border-collapse">
        <thead>
          <tr className="text-xs" style={muted}>
            <th className="pb-2 text-left font-normal">Metric</th>
            <th className="pb-2 pr-4 text-right font-normal">Control</th>
            <th className="pb-2 pr-4 text-right font-normal">Treatment</th>
            <th className="pb-2 pr-4 text-right font-normal">Difference, 95% CI</th>
            <th className="pb-2 pr-4 text-right font-normal">Change</th>
            <th className="relative w-64 pb-2 font-normal tabular">
              {scale.ticks.map((t) => (
                <span key={t} className="absolute bottom-2 -translate-x-1/2" style={{ left: scale.pos(t) }}>
                  {fixed(t * 100, 0)}%
                </span>
              ))}
            </th>
            <th className="pb-2 pl-8 pr-4 text-right font-normal">p-value</th>
            <th className="pb-2 text-left font-normal">Result</th>
          </tr>
        </thead>
        <tbody>
          {GROUPS.map(({ role, title, note }) => {
            const rows = metrics.filter((m) => m.role === role);
            if (rows.length === 0) return null;
            return (
              <Fragment key={role}>
                <tr>
                  <th colSpan={8} className="border-t pb-1 pt-3 text-left text-xs font-normal"
                    style={{ borderColor: "var(--border)", ...muted }}>
                    <span className="font-semibold" style={{ color: "var(--text-secondary)" }}>{title}</span> — {note}
                  </th>
                </tr>
                {rows.map((m) => (
                  <Fragment key={m.name}>
                    <tr style={{ color: "var(--text-primary)" }}>
                      <td className="py-2 pr-4 text-sm">
                        <div className="font-medium">{m.label}</div>
                        <div className={sub} style={muted}>{METHODS[m.test.method]}</div>
                        {m.lower_is_better && <div className={sub} style={muted}>lower is better</div>}
                      </td>
                      <td className={cell}>{withUnit(fixed(m.baseline, m.decimals), m)}</td>
                      <td className={cell}>{withUnit(fixed(m.treated, m.decimals), m)}</td>
                      <td className={cell}><Difference metric={m} test={m.test} /></td>
                      <td className={`${cell} font-medium`}>
                        {m.relative_change === null ? "—" : `${signed(m.relative_change * 100, 1)}%`}
                      </td>
                      <td className="relative p-0">
                        {m.baseline !== 0 && (
                          <Interval test={m.test} baseline={m.baseline} scale={scale} color={COLORS.treatment} />
                        )}
                      </td>
                      <td className={`${cell} pl-8`}>
                        <div>{formatP(m.adjusted_p_value)}</div>
                        {m.role !== "primary" && (
                          <div className={sub} style={muted}>raw {formatP(m.test.p_value)}</div>
                        )}
                      </td>
                      <td className="py-2">
                        <Badge color={CHANGES[m.change].color} icon={CHANGES[m.change].icon}>{CHANGES[m.change].label}</Badge>
                      </td>
                    </tr>
                    {compareRaw && m.unadjusted && (
                      <tr style={{ color: "var(--text-secondary)" }}>
                        <td className="py-1 pl-3 pr-4 text-xs">without CUPED</td>
                        <td /><td />
                        <td className={cell}><Difference metric={m} test={m.unadjusted} /></td>
                        <td className={cell}>{m.baseline === 0 ? "—" : `${signed((m.unadjusted.estimate / m.baseline) * 100, 1)}%`}</td>
                        <td className="relative p-0">
                          {m.baseline !== 0 && (
                            <Interval test={m.unadjusted} baseline={m.baseline} scale={scale} color={COLORS.muted} />
                          )}
                        </td>
                        <td className={`${cell} pl-8`}>
                          <div className={sub} style={muted}>raw {formatP(m.unadjusted.p_value)}</div>
                        </td>
                        <td />
                      </tr>
                    )}
                  </Fragment>
                ))}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
