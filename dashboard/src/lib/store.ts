import { create } from "zustand";
import { api, type Experiment, type Results, type TimeseriesPoint, type Causal } from "./api";

interface State {
  experiments: Experiment[];
  selectedId: string | null;
  results: Results | null;
  timeseries: TimeseriesPoint[];
  causal: Causal | null;
  warehouseReady: boolean;
  loading: boolean;
  error: string | null;

  init: () => Promise<void>;
  select: (id: string) => Promise<void>;
  refreshExperiments: () => Promise<void>;
  loadAnalysis: (id: string) => Promise<void>;
}

export const useStore = create<State>((set, get) => ({
  experiments: [],
  selectedId: null,
  results: null,
  timeseries: [],
  causal: null,
  warehouseReady: false,
  loading: false,
  error: null,

  init: async () => {
    set({ loading: true, error: null });
    try {
      const health = await api.health();
      const experiments = await api.listExperiments();
      set({ warehouseReady: health.warehouse_ready, experiments });
      const first = experiments[0]?.experiment_id ?? null;
      if (first) await get().select(first);
    } catch (e) {
      set({ error: (e as Error).message });
    } finally {
      set({ loading: false });
    }
  },

  refreshExperiments: async () => {
    set({ experiments: await api.listExperiments() });
  },

  select: async (id: string) => {
    set({ selectedId: id, results: null, timeseries: [], causal: null });
    await get().loadAnalysis(id);
  },

  loadAnalysis: async (id: string) => {
    set({ loading: true, error: null });
    try {
      // Results may 404/503 if the experiment has no data yet — that's fine.
      const [results, timeseries] = await Promise.allSettled([
        api.results(id),
        api.timeseries(id),
      ]);
      set({
        results: results.status === "fulfilled" ? results.value : null,
        timeseries: timeseries.status === "fulfilled" ? timeseries.value : [],
      });
    } catch (e) {
      set({ error: (e as Error).message });
    } finally {
      set({ loading: false });
    }
  },
}));
