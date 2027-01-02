import { useStore } from "../lib/store";
import { Empty } from "./ui";

// Shown in place of an experiment's results: why there are none, and what to do.
export function NoResults() {
  const { experiments, selectedId, working, loading, resultsError } = useStore();
  const experiment = experiments.find((e) => e.experiment_id === selectedId);

  if (experiment && working?.id === experiment.experiment_id) {
    const what = working.how === "import" ? "Importing the events" : "Simulating users";
    return <Empty>{what} and rebuilding the tables. The results appear here when it is done.</Empty>;
  }
  if (loading) return <Empty>Loading…</Empty>;
  if (!experiment) return <Empty>No experiments yet. Create one in the Builder, or run <code>make demo</code>.</Empty>;
  if (!experiment.assigned_users) {
    return (
      <Empty>
        {experiment.name} has no data yet.{" "}
        <a href="#builder" className="underline" style={{ color: "var(--text-primary)" }}>
          Import or generate some in the Builder
        </a>
      </Empty>
    );
  }
  return <Empty>No results: {resultsError}</Empty>;
}
