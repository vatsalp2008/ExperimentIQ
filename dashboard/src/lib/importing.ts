// Importing real events: what the API finds in a file, and what it can be told about it
// (see event_import.py).
export interface ImportOptions {
  columns: Record<string, string>; // ours -> theirs. "": not in the file
  assignment_columns: Record<string, string>;
  events: Record<string, string>; // theirs -> ours. "": leave out
  groups: Record<string, string>;
  first_day: string | null;
  last_day: string | null;
  date_order: "day_first" | "month_first" | null;
  skip_bad_rows: boolean;
  existing: "add" | "replace" | null; // if the experiment has data
}

export const NO_OPTIONS: ImportOptions = {
  columns: {}, assignment_columns: {}, events: {}, groups: {},
  first_day: null, last_day: null, date_order: null, skip_bad_rows: false, existing: null,
};

// A name in the file, and what it means here. null: not known, "": left out.
export interface Found {
  name: string;
  means: string | null;
  count: number;
}

export interface ImportReport {
  all_columns: string[];
  columns: Record<string, string>; // ours -> theirs
  all_assignment_columns: string[];
  assignment_columns: Record<string, string>;
  events: Found[];
  groups: Found[];
  n_users_before: number; // 0: the experiment has no data yet
  unclear_date: string | null;
  problems: string[]; // have to be settled first
  bad_rows: string[]; // can also be left out
  notes: string[];
  ready: boolean;
  first_day: string | null;
  last_day: string | null;
  n_rows: number;
  n_control: number;
  n_treatment: number;
  n_events: number;
  first_event: string | null;
  last_event: string | null;
  saved: { n_events: number; n_known_events: number; n_users: number } | null;
}

export const FILE_TYPES = ".csv,.tsv,.txt,.parquet,.json,.jsonl,.ndjson,.gz";

export const EVENT_COLUMNS: Record<string, string> = {
  user_id: "User", event_type: "Event", ts: "Time", variant: "Group",
  session_id: "Session id", event_id: "Event id", page: "Page", revenue: "Revenue",
  device_type: "Device", country: "Country", load_time_ms: "Load time in ms",
  is_error: "Page failed", is_bot: "Is a bot", received_at: "Arrival time",
};
export const ASSIGNMENT_COLUMNS: Record<string, string> = {
  user_id: "User", variant: "Group", assigned_at: "In the group since",
};
export const EVENTS: Record<string, string> = {
  pageview: "page view", click: "click", add_to_cart: "add to cart", purchase: "purchase",
};
export const GROUPS: Record<string, string> = { control: "control", treatment: "treatment" };

const number = (n: number, what: string) => `${n.toLocaleString("en-US")} ${what}${n === 1 ? "" : "s"}`;

// What would count, in one sentence. "": nothing yet.
export function describeImport(r: ImportReport): string {
  if (!r.n_events) return "";
  // With hyphens that don't break a line.
  const days = [r.first_event, r.last_event].map((t) => t?.slice(0, 10).replaceAll("-", "‑")).join(" to ");
  return `${number(r.n_events, "event")} of ${number(r.n_control, "user")} in control and `
    + `${r.n_treatment.toLocaleString("en-US")} in treatment, ${days}.`;
}

export function describeSaved({ n_events, n_known_events, n_users }: NonNullable<ImportReport["saved"]>): string {
  const known = n_known_events ? ` ${number(n_known_events, "event")} had been imported before.` : "";
  return `Imported ${number(n_events, "event")} and ${number(n_users, "new user")}.${known}`;
}
