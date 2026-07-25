import { useState } from "react";
import { api, type Power } from "../lib/api";
import { useStore } from "../lib/store";
import { Badge, Card } from "../components/ui";
import { COLORS } from "../lib/theme";

const STATUS_COLOR: Record<string, string> = {
  running: COLORS.good,
  draft: COLORS.muted,
  stopped: COLORS.warning,
  shipped: COLORS.control,
  rolled_back: COLORS.critical,
};

function ExperimentList() {
  const { experiments, selectedId, select, refreshExperiments } = useStore();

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
              <span className="ml-auto text-xs tabular" style={{ color: "var(--text-muted)" }}>
                {Math.round(e.traffic_split * 100)}% treat
              </span>
            </div>
            <div className="mt-1 text-xs" style={{ color: "var(--text-muted)" }}>{e.experiment_id}</div>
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

function CreateForm() {
  const { refreshExperiments, select } = useStore();
  const [form, setForm] = useState({ experiment_id: "", name: "", hypothesis: "", traffic_split: 0.5 });
  const [msg, setMsg] = useState<string | null>(null);

  async function submit() {
    setMsg(null);
    try {
      const created = await api.createExperiment(form);
      await refreshExperiments();
      await select(created.experiment_id);
      setMsg(`Created ${created.experiment_id}`);
      setForm({ experiment_id: "", name: "", hypothesis: "", traffic_split: 0.5 });
    } catch (e) {
      setMsg((e as Error).message);
    }
  }

  const input = "w-full rounded-md border px-3 py-1.5 text-sm";
  const inputStyle = { borderColor: "var(--border)", background: "var(--surface-1)" };

  return (
    <Card title="New experiment" subtitle="Define, then start from the list">
      <div className="flex flex-col gap-3">
        <input className={input} style={inputStyle} placeholder="experiment_id (e.g. exp_checkout_v2)"
          value={form.experiment_id} onChange={(e) => setForm({ ...form, experiment_id: e.target.value })} />
        <input className={input} style={inputStyle} placeholder="Name"
          value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
        <input className={input} style={inputStyle} placeholder="Hypothesis"
          value={form.hypothesis} onChange={(e) => setForm({ ...form, hypothesis: e.target.value })} />
        <label className="text-xs" style={{ color: "var(--text-secondary)" }}>
          Traffic to treatment: <span className="tabular font-medium">{Math.round(form.traffic_split * 100)}%</span>
          <input type="range" min={0.1} max={0.5} step={0.05} value={form.traffic_split}
            onChange={(e) => setForm({ ...form, traffic_split: Number(e.target.value) })}
            className="mt-1 w-full" />
        </label>
        <button onClick={submit} disabled={!form.experiment_id || !form.name}
          className="rounded-md px-3 py-2 text-sm font-medium text-white disabled:opacity-40"
          style={{ background: COLORS.control }}>
          Create experiment
        </button>
        {msg && <p className="text-xs" style={{ color: "var(--text-secondary)" }}>{msg}</p>}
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
    <label className="flex flex-col gap-1 text-xs" style={{ color: "var(--text-secondary)" }}>
      {label}
      <input type="number" step={step} value={p[key]}
        onChange={(e) => setP({ ...p, [key]: Number(e.target.value) })}
        className="rounded-md border px-2 py-1 text-sm tabular"
        style={{ borderColor: "var(--border)", background: "var(--surface-1)" }} />
    </label>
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
      <button onClick={calc} className="mt-3 w-full rounded-md border px-3 py-2 text-sm font-medium hover:bg-black/5"
        style={{ borderColor: "var(--border)", color: "var(--text-primary)" }}>
        Calculate
      </button>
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

export default function ExperimentBuilder() {
  return (
    <div className="grid gap-5 lg:grid-cols-2">
      <ExperimentList />
      <div className="flex flex-col gap-5">
        <CreateForm />
        <PowerCalculator />
      </div>
    </div>
  );
}
