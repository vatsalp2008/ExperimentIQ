import { useEffect, useState } from "react";
import { useStore } from "./lib/store";
import ExperimentBuilder from "./panels/ExperimentBuilder";
import LiveResults from "./panels/LiveResults";
import Diagnostics from "./panels/Diagnostics";
import CausalInference from "./panels/CausalInference";
import InterferencePanel from "./panels/Interference";
import SQLExplorer from "./panels/SQLExplorer";
import { COLORS } from "./lib/theme";

const TABS = [
  { id: "builder", label: "Builder", el: <ExperimentBuilder /> },
  { id: "results", label: "Live Results", el: <LiveResults /> },
  { id: "diagnostics", label: "Diagnostics", el: <Diagnostics /> },
  { id: "causal", label: "Causal", el: <CausalInference /> },
  { id: "interference", label: "Interference", el: <InterferencePanel /> },
  { id: "sql", label: "SQL Explorer", el: <SQLExplorer /> },
] as const;

type TabId = (typeof TABS)[number]["id"];

export default function App() {
  const { init, warehouseReady, error, experiments, selectedId, select } = useStore();
  const initial = (window.location.hash.replace("#", "") || "builder") as TabId;
  const [tab, setTab] = useState<TabId>(
    TABS.some((t) => t.id === initial) ? initial : "builder",
  );

  useEffect(() => { init(); }, [init]);
  useEffect(() => { window.location.hash = tab; }, [tab]);

  return (
    <div className="mx-auto min-h-full max-w-6xl px-6 py-6">
      <header className="mb-6 flex flex-wrap items-center gap-3">
        <div>
          <h1 className="text-xl font-bold tracking-tight" style={{ color: "var(--text-primary)" }}>ExperimentIQ</h1>
          <p className="text-xs" style={{ color: "var(--text-muted)" }}>
            Experimentation &amp; causal-inference platform
          </p>
        </div>
        <span className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs"
          style={{ color: warehouseReady ? COLORS.good : COLORS.warning, background: `color-mix(in srgb, ${warehouseReady ? COLORS.good : COLORS.warning} 12%, transparent)` }}>
          <span className="h-1.5 w-1.5 rounded-full" style={{ background: warehouseReady ? COLORS.good : COLORS.warning }} />
          {warehouseReady ? "warehouse ready" : "warehouse not built"}
        </span>

        {experiments.length > 0 && (
          <select value={selectedId ?? ""} onChange={(e) => select(e.target.value)}
            className="ml-auto rounded-md border px-3 py-1.5 text-sm"
            style={{ borderColor: "var(--border)", background: "var(--surface-1)", color: "var(--text-primary)" }}>
            {experiments.map((e) => (
              <option key={e.experiment_id} value={e.experiment_id}>{e.name} ({e.experiment_id})</option>
            ))}
          </select>
        )}
      </header>

      <nav className="mb-6 flex gap-1 border-b" style={{ borderColor: "var(--border)" }}>
        {TABS.map((t) => (
          <button key={t.id} onClick={() => setTab(t.id)}
            className="relative px-4 py-2 text-sm font-medium"
            style={{ color: tab === t.id ? "var(--text-primary)" : "var(--text-muted)" }}>
            {t.label}
            {tab === t.id && <span className="absolute inset-x-2 -bottom-px h-0.5 rounded" style={{ background: COLORS.control }} />}
          </button>
        ))}
      </nav>

      {error && (
        <div className="mb-4 rounded-lg border px-4 py-2 text-sm"
          style={{ borderColor: COLORS.critical, color: COLORS.critical, background: `color-mix(in srgb, ${COLORS.critical} 8%, transparent)` }}>
          {error} — is the API running on :8000? Try <code>make api</code>.
        </div>
      )}

      <main>{TABS.find((t) => t.id === tab)!.el}</main>
    </div>
  );
}
