import { useStore } from "../lib/store";
import { Empty } from "./ui";

// Shown in place of an experiment's results: why there are none, and what to do.
export function NoResults() {
  const { experiments, selectedId, generating, loading, resultsError } = useStore();
  const experiment = experiments.find((e) => e.experiment_id === selectedId);

  if (experiment && generating === experiment.experiment_id) {
    return <Empty>Simulating users and rebuilding the tables. The results appear here when it is done.</Empty>;
  }
  if (loading) return <Empty>Loading…</Empty>;
  if (!experiment) return <Empty>No experiments yet. Create one in the Builder, or run <code>make demo</code>.</Empty>;
  if (!experiment.assigned_users) {
    return (
      <Empty>
        {experiment.name} has no data yet.{" "}
        <a href="#builder" className="underline" style={{ color: "var(--text-primary)" }}>
          Generate some in the Builder
        </a>
      </Empty>
    );
  }
  return <Empty>No results: {resultsError}</Empty>;
}
