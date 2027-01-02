import { create } from "zustand";
import { api, type Experiment, type Results, type TimeseriesPoint } from "./api";

type How = "generate" | "import";

interface State {
  experiments: Experiment[];
  selectedId: string | null;
  results: Results | null;
  resultsError: string | null; // why there are no results
  timeseries: TimeseriesPoint[];
  warehouseReady: boolean;
  loading: boolean;
  working: { id: string; how: How } | null; // the experiment that is getting data
  error: string | null;

  init: () => Promise<void>;
  select: (id: string) => Promise<void>;
  refreshExperiments: () => Promise<void>;
  loadAnalysis: (id: string) => Promise<void>;
  fill: <T>(id: string, how: How, load: () => Promise<T>) => Promise<T>;
}

export const useStore = create<State>((set, get) => ({
  experiments: [],
  selectedId: null,
  results: null,
  resultsError: null,
  timeseries: [],
  warehouseReady: false,
  loading: true, // until init() is done
  working: null,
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

  select: async (id) => {
    set({ selectedId: id, results: null, timeseries: [] });
    await get().loadAnalysis(id);
  },

  loadAnalysis: async (id) => {
    set({ loading: true, resultsError: null });
    // An experiment without data has no results; that is not an error of the app.
    const [results, timeseries] = await Promise.allSettled([api.results(id), api.timeseries(id)]);
    if (get().selectedId !== id) return; // another experiment was picked meanwhile
    set({
      loading: false,
      results: results.status === "fulfilled" ? results.value : null,
      resultsError: results.status === "rejected" ? (results.reason as Error).message : null,
      timeseries: timeseries.status === "fulfilled" ? timeseries.value : [],
    });
  },

  // Lives here and not in the forms, so it keeps going when the tab is changed.
  fill: async (id, how, load) => {
    set({ working: { id, how } });
    try {
      const loaded = await load();
      await get().refreshExperiments();
      if (get().selectedId === id) await get().loadAnalysis(id);
      return loaded;
    } finally {
      set({ working: null });
    }
  },
}));
