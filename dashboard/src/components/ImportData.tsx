import { useRef, useState, type ReactNode } from "react";
import { api, type Experiment } from "../lib/api";
import {
  ASSIGNMENT_COLUMNS, EVENTS, EVENT_COLUMNS, FILE_TYPES, GROUPS, NO_OPTIONS,
  describeImport, describeSaved, type Found, type ImportOptions, type ImportReport,
} from "../lib/importing";
import { useStore } from "../lib/store";
import { CHECKS, COLORS, inputProps } from "../lib/theme";
import { Button, Card, Field } from "./ui";

type Files = { events: File | null; assignments: File | null };
const NO_FILES: Files = { events: null, assignments: null };

// Real events for one experiment, from a file. Every choice checks the file again, so what
// you see is what would be imported.
export function ImportData({ experiment }: { experiment: Experiment }) {
  const { working, fill } = useStore();
  const id = experiment.experiment_id;
  const [files, setFiles] = useState(NO_FILES);
  const [options, setOptions] = useState(NO_OPTIONS);
  const [report, setReport] = useState<ImportReport | null>(null);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [round, setRound] = useState(0);        // a new one empties the file inputs
  const checks = useRef(0);        // only the last one counts

  const busy = working !== null;
  const nobody = !report?.n_control && !report?.n_treatment;

  function clear() {
    setFiles(NO_FILES);
    setOptions(NO_OPTIONS);
    setReport(null);
    setRound((r) => r + 1);
  }

  function fail(e: unknown) {
    if (!(e instanceof TypeError)) return setError((e as Error).message);
    // The browser couldn't send the file, and doesn't say why. Choosing the same one again
    // has no effect unless the input is empty.
    clear();
    setError("The file could not be sent. Choose it again: it may have changed. If that doesn't help, check that the API is running.");
  }

  async function check(files: Files, options: ImportOptions) {
    const number = ++checks.current;
    setFiles(files);
    setOptions(options);
    setDone(null);
    setError(null);
    if (!files.events) {
      setReport(null);
      return;
    }
    setChecking(true);
    try {
      const report = await api.importEvents(id, files.events, files.assignments, options, true);
      if (number === checks.current) setReport(report);
    } catch (e) {
      if (number === checks.current) {
        setReport(null);
        fail(e);
      }
    } finally {
      if (number === checks.current) setChecking(false);
    }
  }
  const change = (changes: Partial<ImportOptions>) => check(files, { ...options, ...changes });

  async function importThem() {
    setError(null);
    try {
      const { saved } = await fill(id, "import", () =>
        api.importEvents(id, files.events!, files.assignments, options, false));
      clear();
      setDone(describeSaved(saved!));
    } catch (e) {
      fail(e);
    }
  }

  // Another file has other columns. The settings for the second file stay when only the
  // first one changes, and the other way around.
  const choose = (label: string, hint: string, name: keyof Files, old: Partial<ImportOptions>) => (
    <Field label={label} hint={hint}>
      <input {...inputProps} key={round} type="file" accept={FILE_TYPES} disabled={busy}
        onChange={(e) =>
          check({ ...files, [name]: e.target.files?.[0] ?? null }, { ...options, ...old })} />
    </Field>
  );

  return (
    <Card title="Import data" subtitle={`Real events for ${experiment.name}, from a CSV, Parquet or JSON file`}>
      <div className="flex flex-col gap-3">
        <div className="grid grid-cols-2 gap-3">
          {choose("Events", "One row per event: user, event and time", "events",
            { columns: {}, events: {}, date_order: null, skip_bad_rows: false })}
          {choose("Groups (optional)", "One row per user, if the events don't say the group", "assignments",
            { assignment_columns: {}, groups: {} })}
        </div>

        {report && (
          <fieldset disabled={busy} className="flex flex-col gap-3">
            <Messages report={report} />
            {report.bad_rows.length > 0 && (
              <label className="flex items-center gap-2 text-xs" style={{ color: "var(--text-secondary)" }}>
                <input type="checkbox" checked={options.skip_bad_rows}
                  onChange={(e) => change({ skip_bad_rows: e.target.checked })} />
                Leave these rows out
              </label>
            )}
            {(report.unclear_date || options.date_order) && (
              <Field label={`Dates${report.unclear_date ? ` such as ${report.unclear_date}` : ""}`}>
                <Choice label="Dates" value={options.date_order} placeholder="Choose…"
                  options={{ day_first: "start with the day", month_first: "start with the month" }}
                  onChange={(v) => change({ date_order: v as ImportOptions["date_order"] })} />
              </Field>
            )}
            {report.n_users_before > 0 && (
              <Field label={`Current data of ${report.n_users_before.toLocaleString()} users`}>
                <Choice label="Current data" value={options.existing} placeholder="Choose…"
                  options={{ add: "Keep it, and add this", replace: "Delete it, and start over" }}
                  onChange={(v) => change({ existing: v as ImportOptions["existing"] })} />
              </Field>
            )}

            <Columns title="Columns" ours={EVENT_COLUMNS} theirs={report.all_columns} found={report.columns}
              open={!report.events.length || (nobody && !report.groups.length)}
              onChange={(name, column) => change({ columns: { ...options.columns, [name]: column } })} />
            {report.all_assignment_columns.length > 0 && (
              <Columns title="Columns of the groups" ours={ASSIGNMENT_COLUMNS}
                theirs={report.all_assignment_columns} found={report.assignment_columns}
                open={report.groups.length === 0}
                onChange={(name, column) =>
                  change({ assignment_columns: { ...options.assignment_columns, [name]: column } })} />
            )}
            <Names title="Events" found={report.events} ours={EVENTS} unit="rows"
              onChange={(name, ours) => change({ events: { ...options.events, [name]: ours } })} />
            <Names title="Groups" found={report.groups} ours={GROUPS} unit="users"
              onChange={(name, ours) => change({ groups: { ...options.groups, [name]: ours } })} />

            <div className="grid grid-cols-2 gap-3">
              <Day label="First day of the experiment" hint="What came before is history, for CUPED"
                value={options.first_day ?? report.first_day} onChange={(first_day) => change({ first_day })} />
              <Day label="Last day" hint="Empty: it is still running"
                value={options.last_day ?? report.last_day} onChange={(last_day) => change({ last_day })} />
            </div>
          </fieldset>
        )}

        <Button onClick={importThem} disabled={busy || checking || !report?.ready}>
          {working?.how === "import" ? "Importing…" : "Import data"}
        </Button>
        <p aria-live="polite" className="text-xs" style={{ color: "var(--text-secondary)" }}>
          {working?.how === "import" && "Importing the events, then rebuilding the tables. This usually takes under 20 seconds."}
          {checking && "Checking the file…"}
          {!busy && done && <>{done} <a href="#results" className="underline">See the results</a></>}
          {!busy && error && <span style={{ color: COLORS.critical }}>{error}</span>}
        </p>
      </div>
    </Card>
  );
}

function Messages({ report }: { report: ImportReport }) {
  const list = (texts: string[], { icon, color }: { icon: string; color: string }) =>
    texts.map((text) => (
      <li key={text} className="flex gap-2">
        <span aria-hidden style={{ color }}>{icon}</span>
        <span>{text}</span>
      </li>
    ));
  return (
    <div className="flex flex-col gap-1.5 text-xs" style={{ color: "var(--text-secondary)" }}>
      <p style={{ color: "var(--text-primary)" }}>{describeImport(report)}</p>
      <ul className="flex flex-col gap-1">
        {list(report.problems, CHECKS.fail)}
        {list(report.bad_rows, CHECKS.warn)}
        {list(report.notes, { icon: "·", color: COLORS.muted })}
      </ul>
    </div>
  );
}

function Choice({ label, value, options, placeholder, onChange }: {
  label: string;
  value: string | null; // null: not chosen yet
  options: Record<string, string>; // value -> text
  placeholder?: string;
  onChange: (value: string) => void;
}) {
  return (
    <select {...inputProps} aria-label={label} value={value ?? "?"} onChange={(e) => onChange(e.target.value)}>
      {value === null && <option value="?" disabled>{placeholder}</option>}
      {Object.entries(options).map(([v, text]) => <option key={v} value={v}>{text}</option>)}
    </select>
  );
}

function Section({ title, open, children }: { title: string; open: boolean; children: ReactNode }) {
  return (
    <details open={open} className="rounded-lg border px-3 py-2 text-xs"
      style={{ borderColor: "var(--border)", color: "var(--text-secondary)" }}>
      <summary className="cursor-pointer">{title}</summary>
      <div className="mt-2 max-h-[30rem] overflow-y-auto">{children}</div>
    </details>
  );
}

// Which of their columns is which of ours?
function Columns({ title, ours, theirs, found, open, onChange }: {
  title: string;
  ours: Record<string, string>; // name -> text
  theirs: string[];
  found: Record<string, string>;
  open: boolean;
  onChange: (name: string, column: string) => void;
}) {
  const options = { "": "not in the file", ...Object.fromEntries(theirs.map((c) => [c, c])) };
  return (
    <Section title={`${title}: ${Object.keys(found).length} of ${Object.keys(ours).length} found`} open={open}>
      <div className="grid grid-cols-2 gap-x-3 gap-y-2">
        {Object.entries(ours).map(([name, text]) => (
          <Field key={name} label={text}>
            <Choice label={text} value={found[name] ?? ""} options={options}
              onChange={(column) => onChange(name, column)} />
          </Field>
        ))}
      </div>
    </Section>
  );
}

// What does each of their names mean?
function Names({ title, found, ours, unit, onChange }: {
  title: string;
  found: Found[];
  ours: Record<string, string>;
  unit: string;
  onChange: (name: string, ours: string) => void;
}) {
  if (!found.length) return null;
  const known = found.filter((f) => f.means).length;
  return (
    <Section title={`${title}: ${known} of ${found.length} used`} open>
      <table className="w-full border-collapse">
        <thead>
          <tr className="text-left" style={{ color: "var(--text-muted)" }}>
            <th className="pb-1 font-normal">In the file</th>
            <th className="pb-1 pr-3 text-right font-normal">{unit}</th>
            <th className="pb-1 font-normal">Here</th>
          </tr>
        </thead>
        <tbody>
          {found.map(({ name, means, count }) => (
            <tr key={name}>
              <td className="break-all py-0.5 pr-3" style={{ color: "var(--text-primary)" }}>{name}</td>
              <td className="py-0.5 pr-3 text-right tabular">{count.toLocaleString()}</td>
              <td className="w-44 py-0.5">
                <Choice label={`What is ${name}?`} value={means} placeholder="not known"
                  options={{ ...ours, "": "leave out" }} onChange={(v) => onChange(name, v)} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </Section>
  );
}

// Checks when you are done typing: halfway through a year, a date is a wrong one.
function Day({ label, hint, value, onChange }: {
  label: string; hint: string; value: string | null; onChange: (day: string | null) => void;
}) {
  return (
    <Field label={label} hint={hint}>
      <input {...inputProps} key={value} type="date" defaultValue={value ?? ""}
        onBlur={(e) => { if (e.target.value !== (value ?? "")) onChange(e.target.value || null); }} />
    </Field>
  );
}
