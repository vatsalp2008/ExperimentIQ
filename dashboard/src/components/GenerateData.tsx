import { useEffect, useState } from "react";
import { api, type Experiment, type Scenario } from "../lib/api";
import { useStore } from "../lib/store";
import { COLORS, VERDICTS, inputProps } from "../lib/theme";
import { Badge, Button, Card, Field } from "./ui";

// Simulated users and events for one experiment, with a known right answer.
export function GenerateData({ experiment }: { experiment: Experiment }) {
  const { working, fill } = useStore();
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  const [form, setForm] = useState({ scenario: "winner", n_users: 50_000, n_days: 21 });
  const [replace, setReplace] = useState(false);
  const [done, setDone] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => { api.scenarios().then(setScenarios).catch((e: Error) => setError(e.message)); }, []);

  const scenario = scenarios.find((s) => s.name === form.scenario);
  const verdict = scenario && VERDICTS[scenario.expected_verdict];
  const hasData = experiment.assigned_users > 0;
  const busy = working?.how === "generate";

  async function generate() {
    setDone(null);
    setError(null);
    try {
      const id = experiment.experiment_id;
      const loaded = await fill(id, "generate", () => api.generateData(id, { ...form, replace }));
      setDone(`Loaded ${loaded.n_events.toLocaleString()} events from ${loaded.n_users.toLocaleString()} users.`);
      setReplace(false);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return (
    <Card title="Generate data" subtitle={`Simulated users and events for ${experiment.name}`}>
      <div className="flex flex-col gap-3">
        <Field label="What the change does to users" hint={scenario?.description}>
          <select {...inputProps} value={form.scenario}
            onChange={(e) => setForm({ ...form, scenario: e.target.value })}>
            {scenarios.map((s) => <option key={s.name} value={s.name}>{s.label}</option>)}
          </select>
        </Field>
        {verdict && (
          <p className="flex items-center gap-2 text-xs" style={{ color: "var(--text-secondary)" }}>
            With enough users, the right verdict is
            <Badge color={verdict.color} icon={verdict.icon}>{verdict.label}</Badge>
          </p>
        )}
        <div className="grid grid-cols-2 gap-3">
          <Field label="Users" hint="1,000 to 100,000">
            <input {...inputProps} type="number" min={1000} max={100000} step={1000} value={form.n_users}
              onChange={(e) => setForm({ ...form, n_users: Number(e.target.value) })} />
          </Field>
          <Field label="Days" hint="7 to 28">
            <input {...inputProps} type="number" min={7} max={28} value={form.n_days}
              onChange={(e) => setForm({ ...form, n_days: Number(e.target.value) })} />
          </Field>
        </div>
        {hasData && (
          <label className="flex items-center gap-2 text-xs" style={{ color: "var(--text-secondary)" }}>
            <input type="checkbox" checked={replace} onChange={(e) => setReplace(e.target.checked)} />
            Delete the current data of {experiment.assigned_users.toLocaleString()} users and start over
          </label>
        )}
        <Button onClick={generate} disabled={working !== null || (hasData && !replace)}>
          {busy ? "Generating…" : "Generate data"}
        </Button>
        <p aria-live="polite" className="text-xs" style={{ color: "var(--text-secondary)" }}>
          {busy && "Simulating users, then rebuilding the tables. This usually takes under 20 seconds."}
          {!busy && done && <>{done} <a href="#results" className="underline">See the results</a></>}
          {!busy && error && <span style={{ color: COLORS.critical }}>{error}</span>}
        </p>
      </div>
    </Card>
  );
}
