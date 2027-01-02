// Typed client for the ExperimentIQ FastAPI backend.
import type { ImportOptions, ImportReport } from "./importing";
import type { Reasons, Targeting } from "./targeting";

export const API_BASE =
  import.meta.env.VITE_API_BASE ?? "http://localhost:8000";
export const WS_BASE = API_BASE.replace(/^http/, "ws");

export interface Experiment {
  experiment_id: string;
  name: string;
  hypothesis?: string | null;
  primary_metric?: string | null;
  guardrail_metrics: string[];
  traffic_split: number;
  min_effect: number;
  start_date?: string | null;
  end_date?: string | null;
  status: string;
  targeting: Targeting;
  assigned_users: number; // 0: nothing to analyse yet
}

// A metric an experiment can use as its primary metric or a guardrail.
export interface MetricInfo {
  name: string;
  label: string;
  description: string;
  lower_is_better: boolean;
  unit: string; // "" if it has none
  decimals: number; // how many to show
}

// Something the simulator can do to an experiment's users.
export interface Scenario {
  name: string;
  label: string;
  description: string;
  expected_verdict: Verdict; // given enough users
}

export interface DataRequest {
  scenario: string;
  n_users: number;
  n_days: number;
  replace: boolean;
}

export interface DataLoaded {
  experiment_id: string;
  scenario: string;
  n_users: number;
  n_events: number;
  start_date: string;
  end_date: string;
}

export interface TestResult {
  method: string;
  statistic: number;
  p_value: number;
  estimate: number;
  ci_lower: number;
  ci_upper: number;
  effect_size: number | null;
  significant: boolean;
}

export interface SRM {
  is_srm: boolean;
  chi2_stat: number;
  p_value: number;
  observed_split: number;
  expected_split: number;
  control_n: number;
  treatment_n: number;
}

export interface Cuped {
  theta: number;
  correlation: number;
  variance_reduction_pct: number;
}

export interface Novelty {
  metric: string;
  effect_by_week: number[];
  early_effect: number;
  stabilised_effect: number;
  status: "none" | "possible" | "present";
  decay_ratio: number | null;
  p_value: number | null;
  recommended_min_duration_days: number;
}

export type Verdict = "invalid" | "do_not_ship" | "keep_running" | "ship";

export interface Decision {
  verdict: Verdict;
  reason: string;
  checks: { name: string; label: string; status: "pass" | "warn" | "fail"; detail: string }[];
}

export interface Bayesian {
  model: string;
  prob_treatment_better: number;
  expected_control_rate: number;
  expected_treatment_rate: number;
  expected_absolute_lift: number;
  ci_lower: number;
  ci_upper: number;
  expected_loss_treatment: number;
  expected_loss_control: number;
}

export type MetricRole = "primary" | "guardrail" | "secondary";

export interface MetricResult extends MetricInfo {
  role: MetricRole;
  baseline: number;
  treated: number;
  relative_change: number | null;
  change: "better" | "worse" | "none";
  adjusted_p_value: number;
  test: TestResult;
  unadjusted: TestResult | null;
  cuped: Cuped | null;
}

export interface EffectPower {
  min_effect: number;
  achieved_power: number;
  target_power: number;
  current_n: number;
  required_n: number;
}

export interface Results {
  experiment_id: string;
  n_control: number;
  n_treatment: number;
  srm: SRM;
  metrics: MetricResult[]; // primary, then guardrails, then the rest
  without_data: string[]; // labels of the metrics that are not among them
  always_valid_p: number;
  novelty: Novelty | null;
  power: EffectPower | null;
  bayesian: Bayesian;
  decision: Decision;
}

// The primary metric at the end of one day, with all data up to then.
export interface DayReading {
  day: number; // 1 = the first day
  date: string;
  n_users: number;
  estimate: number;
  ci_lower: number;
  ci_upper: number;
  p_value: number; // valid only on the planned last day
  always_valid_p: number; // valid on every day
}

export interface Sequential {
  metric: string;
  alpha: number;
  days: DayReading[];
  looks: { day: number; boundary: number; p_value: number | null; crossed: boolean }[];
  peeking_stop: number | null;
  planned_stop: number | null;
  always_valid_stop: number | null;
}

// Events that reached the warehouse more than 24 hours after they happened.
export interface LateGroup {
  variant: string;
  total_events: number;
  late_events: number;
  late_rate: number;
}

export interface LateArrivals {
  slowest_hours: number;
  groups: LateGroup[];
  days: (LateGroup & { date: string })[];
}

export interface TimeseriesPoint {
  variant: string;
  event_date: string;
  active_users: number; // and a daily value for every metric
}

// A launch in one of two regions, simulated with a known effect.
export interface DidScenario {
  true_effect: number;
  launch_week: number; // the first week with the change
  n_stores: number; // per region
  att: number;
  ci_lower: number;
  ci_upper: number;
  p_value: number;
  parallel_trends_p: number;
  after_vs_before: number;
  region_vs_region: number;
  // gap: treated - control, minus what it was before the launch
  weeks: { period: number; treated: number; control: number; gap: number; ci_lower: number; ci_upper: number }[];
}

export interface Causal {
  did: { att: number; ci_lower: number; ci_upper: number; p_value: number; n: number };
  did_scenario: DidScenario;
  psm: {
    true_effect: number;
    naive_estimate: number;
    att: number;
    ci_lower: number;
    ci_upper: number;
    n_treated: number;
    smd_before: Record<string, number>;
    smd_after: Record<string, number>;
  };
  synthetic_control: {
    weeks: number[];
    treated: number[];
    synthetic: number[];
    treatment_start: number;
    att: number;
    pre_rmse: number;
    true_effect: number;
    weights: number[];
  };
}

export interface Interference {
  cluster: {
    naive_p_value: number;
    cluster_p_value: number;
    icc: number;
    design_effect: number;
    n_clusters: number;
    n_units: number;
    true_effect: number;
  };
  spillover: {
    slope: number;
    intercept: number;
    p_value: number;
    is_present: boolean;
    correlation: number;
    true_slope: number;
    points: { exposure: number; outcome: number }[];
  };
}

export interface AssignmentLookup {
  experiment_id: string;
  user_id: string;
  eligible: boolean | null; // null: it depends on something we don't know about them
  because: Reasons;
  variant: string | null; // null: not eligible
  assigned_at: string | null; // null: not assigned yet, this is what they would get
  bucket: number;
  traffic_split: number;
}

export interface RegistryExperiment {
  experiment_id: string;
  version: number;
  name: string;
  status: string;
  traffic_split: number;
  min_effect: number;
  config_hash: string;
}

export interface Power {
  baseline_rate: number;
  mde: number;
  alpha: number;
  power: number;
  n_per_variant: number;
  total_n: number;
  estimated_days_to_significance: number | null;
}

export interface QueryResult {
  columns: string[];
  rows: unknown[][];
  row_count: number;
  truncated: boolean;
}

// One step of what DuckDB did to answer a query.
export interface PlanStep {
  depth: number; // a step works on the rows of the deeper steps below it
  name: string; // DuckDB's name for it, such as HASH_JOIN
  detail: string;
  rows: number; // rows it handed on
  rows_read: number | null; // only for scans: rows it had to look at
  ms: number; // added up over all threads
}

export interface QueryPlan {
  total_ms: number;
  steps: PlanStep[]; // the last step first
}

// One question, answered from raw events and from the dbt mart.
export interface Benchmark {
  n_events: number;
  raw_ms: number;
  mart_ms: number;
  speedup: number;
  rows_match: boolean; // false: the mart is out of date
  raw_sql: string;
  mart_sql: string;
}

// Validation errors arrive as a list, one entry per bad field. Messages written for
// this app say what is wrong by themselves; the generic ones need the field's name.
function readable(detail: unknown): string {
  if (!Array.isArray(detail)) return String(detail);
  return detail
    .map(({ msg, loc }: { msg: string; loc: (string | number)[] }) => {
      const own = msg.replace(/^Value error, /, "");
      return own === msg ? `${loc.at(-1)}: ${msg}` : own;
    })
    .join("; ");
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!res.ok) {
    let detail: unknown = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      /* not JSON: keep the status text */
    }
    throw new Error(readable(detail));
  }
  return res.json() as Promise<T>;
}

export const api = {
  health: () => req<{ status: string; warehouse_ready: boolean; built_at: string | null }>("/health"),
  listExperiments: () => req<Experiment[]>("/experiments"),
  getExperiment: (id: string) => req<Experiment>(`/experiments/${id}`),
  createExperiment: (body: Partial<Experiment>) =>
    req<Experiment>("/experiments", { method: "POST", body: JSON.stringify(body) }),
  generateData: (id: string, body: DataRequest) =>
    req<DataLoaded>(`/experiments/${id}/data`, { method: "POST", body: JSON.stringify(body) }),
  importEvents: (
    id: string, events: File, assignments: File | null, options: ImportOptions, dryRun: boolean,
  ) => {
    const body = new FormData();
    body.append("events", events);
    if (assignments) body.append("assignments", assignments);
    body.append("options", JSON.stringify(options));
    body.append("dry_run", String(dryRun));
    // No headers: the browser says itself how it separates the files.
    return req<ImportReport>(`/experiments/${id}/import`, { method: "POST", body, headers: {} });
  },
  metrics: () => req<MetricInfo[]>("/meta/metrics"),
  scenarios: () => req<Scenario[]>("/meta/scenarios"),
  transition: (id: string, action: "start" | "stop" | "archive") =>
    req<Experiment>(`/experiments/${id}/${action}`, { method: "POST" }),
  results: (id: string) => req<Results>(`/results/${id}`),
  sequential: (id: string) => req<Sequential>(`/results/${id}/sequential`),
  lateArrivals: (id: string) => req<LateArrivals>(`/health/late/${id}`),
  timeseries: (id: string) => req<TimeseriesPoint[]>(`/experiments/${id}/timeseries`),
  causal: (id: string) => req<Causal>(`/causal/${id}`),
  interference: () => req<Interference>("/interference"),
  power: (p: { baseline_rate: number; mde: number; alpha: number; power: number; daily_traffic_per_variant: number }) =>
    req<Power>(
      `/meta/power?` +
        new URLSearchParams(
          Object.entries(p).map(([k, v]) => [k, String(v)]),
        ).toString(),
    ),
  query: (sql: string) =>
    req<QueryResult>("/query", { method: "POST", body: JSON.stringify({ sql }) }),
  explain: (sql: string) =>
    req<QueryPlan>("/query/explain", { method: "POST", body: JSON.stringify({ sql }) }),
  benchmark: (id: string) => req<Benchmark>(`/benchmark/${id}`),
  registry: () => req<RegistryExperiment[]>("/registry/experiments"),
  userAssignments: (userId: string) =>
    req<{ user_id: string; assignments: AssignmentLookup[] }>(`/users/${userId}/assignments`),
};
