import { create } from "zustand";
import { api, type Experiment, type Results, type TimeseriesPoint } from "./api";

type How = "generate" | "import";

interface Analysis {
  results: Results | null;
  resultsError: string | null; // why there are no results
  timeseries: TimeseriesPoint[];
}

interface State extends Analysis {
  experiments: Experiment[];
  selectedId: string | null;
  warehouseReady: boolean;
  builtAt: string | null; // when the results were calculated; null: we can't tell
  connected: boolean; // false: the API is away
  loading: boolean;
  working: { id: string; how: How } | null; // the experiment that is getting data
  error: string | null;

  init: () => Promise<void>;
  refresh: (builtAt: string) => Promise<void>;
  setConnected: (connected: boolean) => void;
  select: (id: string) => Promise<void>;
  refreshExperiments: () => Promise<void>;
  loadAnalysis: (id: string) => Promise<void>;
  fill: <T>(id: string, how: How, load: () => Promise<T>) => Promise<T>;
}

async function analyze(id: string): Promise<Analysis> {
  // An experiment without data has no results; that is not an error of the app.
  const [results, timeseries] = await Promise.allSettled([api.results(id), api.timeseries(id)]);
  return {
    results: results.status === "fulfilled" ? results.value : null,
    resultsError: results.status === "rejected" ? (results.reason as Error).message : null,
    timeseries: timeseries.status === "fulfilled" ? timeseries.value : [],
  };
}

// Runs one after the other, so that news can't overtake the first load.
let last: Promise<void> = Promise.resolve();
const inTurn = (work: () => Promise<void>) => (last = last.then(work));

export const useStore = create<State>((set, get) => {
  async function load() {
    set({ loading: true, error: null });
    try {
      const health = await api.health();
      const experiments = await api.listExperiments();
      set({ warehouseReady: health.warehouse_ready, builtAt: health.built_at, experiments });
      const first = experiments[0]?.experiment_id ?? null;
      if (first) await get().select(first);
    } catch (e) {
      set({ error: (e as Error).message });
    } finally {
      set({ loading: false });
    }
  }

  return {
    experiments: [],
    selectedId: null,
    results: null,
    resultsError: null,
    timeseries: [],
    warehouseReady: false,
    builtAt: null,
    connected: true,
    loading: true, // until init() is done
    working: null,
    error: null,

    init: () => inTurn(load),

    // There are new results. What is on the screen stays there until they have arrived.
    refresh: (builtAt) => inTurn(async () => {
      if (builtAt === get().builtAt) return;
      set({ builtAt });
      try {
        const id = get().selectedId;
        const experiments = await api.listExperiments();
        if (!id || !experiments.some((e) => e.experiment_id === id)) return await load();
        const analysis = await analyze(id);
        set({ experiments, warehouseReady: true });
        if (get().selectedId === id) set(analysis); // or another one was picked meanwhile
      } catch {
        // The API is gone again. As soon as it is back, we hear about it.
      }
    }),

    // After an interruption nobody knows what has changed. So forget how old the results are,
    // and the next message loads them again.
    setConnected: (connected) => {
      set(connected ? { connected } : { connected, builtAt: null });
      if (connected && get().error) inTurn(load);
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
      const analysis = await analyze(id);
      if (get().selectedId !== id) return; // another experiment was picked meanwhile
      set({ loading: false, ...analysis });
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
  };
});
