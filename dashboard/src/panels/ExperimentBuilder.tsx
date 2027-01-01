import { useEffect, useState } from "react";
import {
  api, type AssignmentLookup, type MetricInfo, type Power, type RegistryExperiment,
} from "../lib/api";
import { useStore } from "../lib/store";
import { GenerateData } from "../components/GenerateData";
import { Badge, Button, Card, Empty, Field } from "../components/ui";
import { COLORS, inputProps, variantColor } from "../lib/theme";

const STATUS_COLOR: Record<string, string> = {
  running: COLORS.good,
  draft: COLORS.muted,
  stopped: COLORS.warning,
  shipped: COLORS.control,
  rolled_back: COLORS.critical,
  archived: COLORS.muted,
};

function ExperimentList({ metrics }: { metrics: MetricInfo[] }) {
  const { experiments, selectedId, select, refreshExperiments } = useStore();
  const [versions, setVersions] = useState<Record<string, number>>({});

  useEffect(() => {
    api.registry()
      .then((r: RegistryExperiment[]) =>
        setVersions(Object.fromEntries(r.map((e) => [e.experiment_id, e.version]))))
      .catch(() => {});
  }, [experiments]);

  const label = (name?: string | null) => metrics.find((m) => m.name === name)?.label ?? name;

  async function act(id: string, action: "start" | "stop" | "archive") {
    await api.transition(id, action);
    await refreshExperiments();
    if (id === selectedId) await select(id);
  }

  return (
    <Card title="Experiments" subtitle="Select one to analyse; run lifecycle actions">
      <ul className="flex flex-col gap-2">
        {experiments.map((e) => (
          <li
            key={e.experiment_id}
            className="rounded-lg border p-3"
            style={{
              borderColor: e.experiment_id === selectedId ? COLORS.control : "var(--border)",
              background: e.experiment_id === selectedId ? "color-mix(in srgb, var(--control) 6%, transparent)" : "transparent",
            }}
          >
            <div className="flex items-center gap-2">
              <button
                onClick={() => select(e.experiment_id)}
                className="text-left text-sm font-medium hover:underline"
                style={{ color: "var(--text-primary)" }}
              >
                {e.name}
              </button>
              <Badge color={STATUS_COLOR[e.status] ?? COLORS.muted}>{e.status}</Badge>
              {versions[e.experiment_id] && (
                <span className="rounded border px-1.5 text-xs tabular"
                  style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}>
                  v{versions[e.experiment_id]}
                </span>
              )}
              <span className="ml-auto text-xs tabular" style={{ color: "var(--text-muted)" }}>
                {Math.round(e.traffic_split * 100)}% treat
              </span>
            </div>
            <div className="mt-1 text-xs" style={{ color: "var(--text-muted)" }}>
              {e.experiment_id} · {label(e.primary_metric)} ·{" "}
              {e.assigned_users ? `${e.assigned_users.toLocaleString()} users` : "no data yet"}
            </div>
            <div className="mt-2 flex gap-1.5">
              {(["start", "stop", "archive"] as const).map((a) => (
                <button
                  key={a}
                  onClick={() => act(e.experiment_id, a)}
                  className="rounded border px-2 py-0.5 text-xs capitalize hover:bg-black/5"
                  style={{ borderColor: "var(--border)", color: "var(--text-secondary)" }}
                >
                  {a}
                </button>
              ))}
            </div>
          </li>
        ))}
      </ul>
    </Card>
  );
}

const NEW_EXPERIMENT = {
  experiment_id: "", name: "", hypothesis: "", traffic_split: 0.5,
  primary_metric: "purchase_rate", guardrail_metrics: [] as string[], min_effect: 0.1,
};

function CreateForm({ metrics }: { metrics: MetricInfo[] }) {
  const { refreshExperiments, select, selectedId } = useStore();
  const [form, setForm] = useState(NEW_EXPERIMENT);
  const [created, setCreated] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const primary = metrics.find((m) => m.name === form.primary_metric);

  async function submit() {
    setError(null);
    try {
      const { experiment_id } = await api.createExperiment(form);
      await refreshExperiments();
      await select(experiment_id);
      setCreated(experiment_id);
      setForm(NEW_EXPERIMENT);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const text = (label: string, key: "experiment_id" | "name" | "hypothesis", placeholder: string) => (
    <Field label={label}>
      <input {...inputProps} placeholder={placeholder} value={form[key]}
        onChange={(e) => setForm({ ...form, [key]: e.target.value })} />
    </Field>
  );

  return (
    <Card title="New experiment" subtitle="Decide what counts as success before looking at any data">
      <div className="flex flex-col gap-3">
        <div className="grid grid-cols-2 gap-3">
          {text("Id", "experiment_id", "exp_checkout_v2")}
          {text("Name", "name", "Shorter checkout")}
        </div>
        {text("Hypothesis", "hypothesis", "Fewer steps lead to more purchases")}

        <div className="grid grid-cols-2 gap-3">
          <Field label="Primary metric" hint={primary?.description}>
            <select {...inputProps} value={form.primary_metric}
              onChange={(e) => setForm({
                ...form,
                primary_metric: e.target.value,
                // A metric has one role, so the new primary stops being a guardrail.
                guardrail_metrics: form.guardrail_metrics.filter((g) => g !== e.target.value),
              })}>
              {metrics.map((m) => <option key={m.name} value={m.name}>{m.label}</option>)}
            </select>
          </Field>
          <Field label="Smallest change worth finding (%)" hint="Smaller changes need more users">
            <input {...inputProps} type="number" min={1} max={100} value={Math.round(form.min_effect * 100)}
              onChange={(e) => setForm({ ...form, min_effect: Number(e.target.value) / 100 })} />
          </Field>
        </div>

        <fieldset className="text-xs" style={{ color: "var(--text-secondary)" }}>
          <legend className="mb-1">Guardrails: metrics that must not get worse</legend>
          <div className="flex flex-wrap gap-x-4 gap-y-1.5">
            {metrics.filter((m) => m.name !== form.primary_metric).map((m) => (
              <label key={m.name} className="inline-flex items-center gap-1.5" title={m.description}>
                <input type="checkbox" checked={form.guardrail_metrics.includes(m.name)}
                  onChange={(e) => setForm({
                    ...form,
                    guardrail_metrics: e.target.checked
                      ? [...form.guardrail_metrics, m.name]
                      : form.guardrail_metrics.filter((g) => g !== m.name),
                  })} />
                {m.label}
              </label>
            ))}
          </div>
        </fieldset>

        <Field label={<>Traffic to treatment: {Math.round(form.traffic_split * 100)}%</>}>
          <input type="range" min={0.1} max={0.5} step={0.05} value={form.traffic_split}
            onChange={(e) => setForm({ ...form, traffic_split: Number(e.target.value) })} />
        </Field>
        <Button onClick={submit} disabled={!form.experiment_id || !form.name || !(form.min_effect > 0)}>
          Create experiment
        </Button>
        <p aria-live="polite" className="text-xs" style={{ color: "var(--text-secondary)" }}>
          {error && <span style={{ color: COLORS.critical }}>{error}</span>}
          {!error && created && created === selectedId && `Created ${created}. Generate data for it below.`}
        </p>
      </div>
    </Card>
  );
}

function PowerCalculator() {
  const [p, setP] = useState({ baseline_rate: 0.05, mde: 0.01, alpha: 0.05, power: 0.8, daily_traffic_per_variant: 5000 });
  const [res, setRes] = useState<Power | null>(null);
  const [err, setErr] = useState<string | null>(null);

  async function calc() {
    setErr(null);
    try {
      setRes(await api.power(p));
    } catch (e) {
      setErr((e as Error).message);
    }
  }

  const field = (label: string, key: keyof typeof p, step: number) => (
    <Field label={label}>
      <input {...inputProps} type="number" step={step} value={p[key]}
        onChange={(e) => setP({ ...p, [key]: Number(e.target.value) })} />
    </Field>
  );

  return (
    <Card title="Power / sample size" subtitle="How many users to detect the effect you care about">
      <div className="grid grid-cols-2 gap-3">
        {field("Baseline rate", "baseline_rate", 0.005)}
        {field("MDE (abs.)", "mde", 0.005)}
        {field("Alpha", "alpha", 0.01)}
        {field("Power", "power", 0.05)}
        {field("Daily traffic / variant", "daily_traffic_per_variant", 500)}
      </div>
      <Button onClick={calc} secondary className="mt-3 w-full">Calculate</Button>
      {err && <p className="mt-2 text-xs" style={{ color: COLORS.critical }}>{err}</p>}
      {res && (
        <div className="mt-3 grid grid-cols-3 gap-3 text-center">
          <div><div className="text-xs" style={{ color: "var(--text-muted)" }}>N / variant</div>
            <div className="text-xl font-semibold tabular">{res.n_per_variant.toLocaleString()}</div></div>
          <div><div className="text-xs" style={{ color: "var(--text-muted)" }}>Total N</div>
            <div className="text-xl font-semibold tabular">{res.total_n.toLocaleString()}</div></div>
          <div><div className="text-xs" style={{ color: "var(--text-muted)" }}>Est. days</div>
            <div className="text-xl font-semibold tabular">{res.estimated_days_to_significance?.toFixed(1) ?? "—"}</div></div>
        </div>
      )}
    </Card>
  );
}

function AssignmentLookup() {
  const [userId, setUserId] = useState("user_0000042");
  const [rows, setRows] = useState<AssignmentLookup[] | null>(null);
  const [err, setErr] = useState<string | null>(null);

  async function lookup() {
    setErr(null);
    try {
      const res = await api.userAssignments(userId.trim());
      setRows(res.assignments);
    } catch (e) {
      setErr((e as Error).message);
    }
  }

  return (
    <Card title="Assignment lookup" subtitle="Which variant is a user in? For somebody new: which one would they get?">
      <div className="flex gap-2">
        <input {...inputProps} aria-label="User id" value={userId} onChange={(e) => setUserId(e.target.value)} />
        <Button onClick={lookup}>Look up</Button>
      </div>
      {err && <p className="mt-2 text-xs" style={{ color: COLORS.critical }}>{err}</p>}
      {rows && (rows.length === 0 ? (
        <div className="mt-3"><Empty>No running experiments.</Empty></div>
      ) : (
        <table className="mt-3 w-full border-collapse text-sm">
          <thead>
            <tr className="text-left text-xs" style={{ color: "var(--text-muted)" }}>
              <th className="pb-1 font-normal">Experiment</th>
              <th className="pb-1 font-normal">Variant</th>
              <th className="pb-1 font-normal">Assigned</th>
              <th className="pb-1 text-right font-normal">Bucket</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((a) => (
              <tr key={a.experiment_id}>
                <td className="py-1" style={{ color: "var(--text-primary)" }}>{a.experiment_id}</td>
                <td className="py-1"><Badge color={variantColor(a.variant)}>{a.variant}</Badge></td>
                <td className="py-1 tabular" style={{ color: "var(--text-secondary)" }}>{a.assigned_at?.slice(0, 10) ?? "not yet"}</td>
                <td className="py-1 text-right tabular" style={{ color: "var(--text-secondary)" }}>{a.bucket.toFixed(4)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ))}
      <p className="mt-3 text-xs" style={{ color: "var(--text-muted)" }}>
        Users assigned by the assignment service show up here after <code>make sync-assignments</code>.
      </p>
    </Card>
  );
}

export default function ExperimentBuilder() {
  const experiment = useStore((s) => s.experiments.find((e) => e.experiment_id === s.selectedId));
  const [metrics, setMetrics] = useState<MetricInfo[]>([]);
  useEffect(() => { api.metrics().then(setMetrics).catch(() => {}); }, []);

  return (
    <div className="grid gap-5 lg:grid-cols-2">
      <div className="flex flex-col gap-5">
        <ExperimentList metrics={metrics} />
        <PowerCalculator />
        <AssignmentLookup />
      </div>
      <div className="flex flex-col gap-5">
        <CreateForm metrics={metrics} />
        {experiment && <GenerateData key={experiment.experiment_id} experiment={experiment} />}
      </div>
    </div>
  );
}
