"""Real events for an experiment, from a CSV, Parquet or JSON file.

Every company names its columns and events differently. So a file is checked first: the
report says which columns, events and groups were recognized, and which rows have problems.
Nothing is written until all of that is settled, and then it is everything or nothing.

    python cli.py import-data exp_checkout events.csv --dry-run

Each row needs a user, an event name and a time. Each user needs a group: from a column,
from a second file, or from the assignment service. All else is optional.

Everything happens in a DuckDB in memory, as SQL over whole columns. That way a million
rows take a few seconds.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, get_args

import duckdb
from pydantic import BaseModel, ConfigDict

import db
from assignment_service.models import EventType, Variant
from dbt_build import run_dbt_build
from experiment_data import DataExistsError, delete
from registry import experiment_change, record_version
from stats_engine import srm
from table_files import VALUE_MACROS, TableFile, date_formats, date_order, open_table

# What we need to know about an event, and the names such a column often has. Names are
# compared without capitals, spaces and punctuation.
_USER = ["userid", "user", "uid", "visitorid", "visitor", "customerid", "clientid",
         "distinctid", "anonymousid", "userpseudoid", "memberid"]
_GROUP = ["variant", "group", "variation", "arm", "testgroup", "experimentgroup", "cell",
          "bucket", "treatment"]
_TIME = ["ts", "timestamp", "eventtime", "eventtimestamp", "time", "datetime", "occurredat",
         "createdat", "date"]
EVENT_COLUMNS = {
    "user_id": _USER,
    "event_type": ["eventtype", "eventname", "event", "action", "type", "name"],
    "ts": _TIME,
    "variant": _GROUP,
    "session_id": ["sessionid", "session", "visitid"],
    "event_id": ["eventid", "insertid", "messageid", "uuid", "id"],
    "page": ["page", "pagepath", "path", "url", "pageurl", "pagelocation", "currenturl"],
    "revenue": ["revenue", "amount", "ordervalue", "value", "total", "price"],
    "device_type": ["devicetype", "device", "devicecategory", "platform"],
    "country": ["country", "countrycode"],
    "load_time_ms": ["loadtimems", "loadtime", "pageloadtime", "pageloadms"],
    "is_error": ["iserror", "error", "failed"],
    "is_bot": ["isbot", "bot"],
    "received_at": ["receivedat", "loadedat", "ingestedat"],
}
ASSIGNMENT_COLUMNS = {
    "user_id": [*_USER, "id"],
    "variant": _GROUP,
    "assigned_at": ["assignedat", "exposedat", "firstexposure", *_TIME],
}
_EVENTS: dict[EventType, list[str]] = {
    "pageview": ["pageview", "view", "pageviewed", "viewpage", "viewedpage", "screenview",
                 "screen", "page", "visit"],
    "click": ["click", "clicked", "tap", "buttonclicked", "linkclicked", "elementclicked"],
    "add_to_cart": ["addtocart", "addedtocart", "productadded", "cart"],
    "purchase": ["purchase", "purchased", "ordercompleted", "orderplaced", "order", "buy",
                 "bought", "checkoutcompleted", "transaction"],
}
_GROUPS: dict[Variant, list[str]] = {
    "control": ["control", "ctrl", "a", "0", "baseline", "original", "off", "false"],
    "treatment": ["treatment", "b", "1", "test", "variant", "variation", "new", "on", "true"],
}
_NEEDED = {"user_id": "the user", "event_type": "the event's name", "ts": "the time"}

# What can be wrong with a row: the words for it, when it is, and the value to show.
_EVENT_CHECKS = [
    ("no user", "user_id is null", "null"),
    ("no event name", "event is null", "null"),
    ("no time", "ts_text is null", "null"),
    ("a time that can''t be read", "ts is null", "ts_text"),
    ("a revenue that is not a number",
     "event_type = 'purchase' and revenue is null and revenue_text is not null", "revenue_text"),
    ("a load time that is not a number of milliseconds",
     "load_time_text is not null and (load_time_ms is null or load_time_ms < 0)", "load_time_text"),
    ("a failed page that is neither yes nor no",
     "is_error is null and is_error_text is not null", "is_error_text"),
    ("a bot that is neither yes nor no", "is_bot is null and is_bot_text is not null", "is_bot_text"),
    ("an arrival time that can''t be read",
     "received_at is null and received_text is not null", "received_text"),
]
_ASSIGNMENT_CHECKS = [
    ("no user", "user_id is null", "null"),
    ("a time that can''t be read", "since is null and assigned_at is not null", "assigned_at"),
]
_MAX_EVENT_NAMES = 1_000


class ImportProblem(ValueError):
    """The file can't be imported like this. The message says why."""


class NotReady(ImportProblem):
    """Something has to be settled first."""

    def __init__(self, report: ImportReport) -> None:
        super().__init__(" ".join(report.problems + report.bad_rows))
        self.report = report


class ImportOptions(BaseModel):
    """What the files don't say by themselves, or where a guess was wrong."""
    model_config = ConfigDict(extra="forbid")

    columns: dict[Literal[*EVENT_COLUMNS], str] = {}        # ours -> theirs; "": not in there
    assignment_columns: dict[Literal[*ASSIGNMENT_COLUMNS], str] = {}
    events: dict[str, Literal[*get_args(EventType), ""]] = {}   # theirs -> ours; "": leave out
    groups: dict[str, Literal[*get_args(Variant), ""]] = {}
    first_day: date | None = None       # of the experiment; what came before is history
    last_day: date | None = None
    date_order: Literal["day_first", "month_first"] | None = None   # of dates like 6/1/2026
    skip_bad_rows: bool = False
    existing: Literal["add", "replace"] | None = None       # if the experiment has data


class Found(BaseModel):
    """A name in the file, and what it means to us."""
    name: str
    means: str | None                   # None: not recognized, "": left out on purpose
    count: int                          # rows with this event, or users in this group


class Saved(BaseModel):
    n_events: int
    n_known_events: int                 # were there already, from an earlier import
    n_users: int                        # new in this experiment


class ImportReport(BaseModel):
    experiment_id: str
    all_columns: list[str]
    columns: dict[str, str]             # ours -> theirs
    all_assignment_columns: list[str] = []
    assignment_columns: dict[str, str] = {}
    events: list[Found] = []
    groups: list[Found] = []

    n_users_before: int = 0             # with data already: add to it, or replace it?
    unclear_date: str | None = None     # such as 6/1/2026: June 1, or January 6?
    problems: list[str] = []            # have to be settled first
    bad_rows: list[str] = []            # can also be left out
    notes: list[str] = []
    ready: bool = False

    first_day: date | None = None       # of the experiment, which may be known from before
    last_day: date | None = None        # None: it is still running
    n_rows: int = 0
    n_control: int = 0                  # users with events in the experiment
    n_treatment: int = 0
    n_events: int = 0                   # in the experiment
    n_earlier_events: int = 0           # from before the user was in it
    first_event: datetime | None = None
    last_event: datetime | None = None
    saved: Saved | None = None


def check(
    experiment_id: str, events: Path, assignments: Path | None = None,
    options: ImportOptions = ImportOptions(),
) -> ImportReport:
    """What is in the files, and can it be imported? Writes nothing."""
    with duckdb.connect() as con:
        return _Staging(con, experiment_id, options).run(events, assignments)


def load(
    experiment_id: str, events: Path, assignments: Path | None = None,
    options: ImportOptions = ImportOptions(),
) -> ImportReport:
    """Check the files, and write them to the raw layer if there is nothing to settle."""
    with TemporaryDirectory(prefix="experimentiq-import-") as folder:
        with duckdb.connect() as con:
            staging = _Staging(con, experiment_id, options)
            report = staging.run(events, assignments)
            if not report.ready:
                raise NotReady(report)
            for table in ("new_events", "new_assignments", "new_users"):
                con.execute(f"copy {table} to '{folder}/{table}.parquet'")
        _write(staging, Path(folder))
    return report


def import_data(experiment_id: str, *args, **kwargs) -> ImportReport:
    """:func:`load`, then rebuild the dbt models so the results can be read."""
    report = load(experiment_id, *args, **kwargs)
    run_dbt_build(db.DUCKDB_PATH)       # the one that load() wrote to
    return report


class _Staging:
    """Turns the files into ``new_events``, ``new_assignments`` and ``new_users``, which
    look like tables of the raw layer. Each step adds to the report."""

    def __init__(
        self, con: duckdb.DuckDBPyConnection, experiment_id: str, options: ImportOptions
    ) -> None:
        self.con = con
        self.options = options
        self.report = report = ImportReport(experiment_id=experiment_id, all_columns=[], columns={})
        con.execute("set TimeZone = 'UTC'")         # what a time without a zone means
        con.execute(VALUE_MACROS)
        with db.read_conn() as warehouse:
            row = warehouse.execute(
                "select traffic_split, start_date, end_date from raw.experiments "
                "where experiment_id = ?", [experiment_id],
            ).fetchone()
            if row is None:
                raise ImportProblem(f"unknown experiment '{experiment_id}'")
            self.split, self.start, self.end = row
            assigned = warehouse.execute(  # noqa: F841 - the next statement reads it
                "select user_id, variant, assigned_at from raw.assignments "
                "where experiment_id = ?", [experiment_id],
            ).df()
            report.n_users_before = _count_users_with_events(warehouse, experiment_id)
        con.execute("create table known as select * from assigned")
        if options.first_day:
            self.start = datetime.combine(options.first_day, datetime.min.time())
        if options.last_day:
            self.end = datetime.combine(options.last_day, datetime.min.time()) + timedelta(days=1)

    def run(self, events: Path, assignments: Path | None) -> ImportReport:
        report = self.report
        if self._read_events(events) and self._name_events():
            self._read_values()
            self._find_members(assignments)
            self._build_events()
            self._count()
        if report.n_users_before and self.options.existing is None:
            report.problems.append(
                f"The experiment already has data of {n_of(report.n_users_before, 'user')}. "
                "Add to it, or replace it?"
            )
        report.ready = not report.problems and (self.options.skip_bad_rows or not report.bad_rows)
        return report

    def _all(self, sql: str, parameters: list | None = None) -> list[tuple]:
        return self.con.execute(sql, parameters).fetchall()

    # --- The events file ------------------------------------------------------
    def _read_events(self, path: Path) -> bool:
        report, file = self.report, open_table(self.con, path)
        report.all_columns = list(file.columns)
        report.columns = _recognize(file, EVENT_COLUMNS, self.options.columns)
        report.problems += [
            f"Which column is {what}?" for name, what in _NEEDED.items()
            if name not in report.columns
        ]
        if report.problems:
            return False
        self._read(file, "events", EVENT_COLUMNS, report.columns)
        report.n_rows = self._all("select count(*) from events")[0][0]
        if not report.n_rows:
            report.problems.append(f"There are no rows in '{path.name}'.")
        return bool(report.n_rows)

    def _read(
        self, file: TableFile, table: str, ours: Iterable[str], theirs: dict[str, str]
    ) -> None:
        """Create ``table`` with our columns, all of them still as text."""
        text = {name: f"or_null({file.columns[column]})" for name, column in theirs.items()}
        if "country" in text:           # NA is Namibia
            text["country"] = f"nullif(trim({file.columns[theirs['country']]}), '')"
        file.copy_to(self.con, table, {name: text.get(name, "null::varchar") for name in ours})
        if broken := file.broken_lines(self.con):
            count, line, error = broken
            self.report.bad_rows.append(
                f"{n_of(count, 'line')} of '{file.path.name}' can't be read (line {line}: {error})."
            )

    def _name_events(self) -> bool:
        """Create ``event_names``: what each of their events is called here."""
        names = self._all(
            "select event_type, count(*) from events where event_type is not null "
            "group by 1 order by 2 desc, 1")
        if len(names) > _MAX_EVENT_NAMES:
            column = self.report.columns["event_type"]
            self.report.problems.append(
                f"Column '{column}' has {len(names):,} different event names. "
                "Is it really the event's name?")
            return False
        known = {name: event for event, others in _EVENTS.items() for name in others}
        self.report.events = [
            Found(name=name, means=self.options.events.get(name, known.get(_simple(name))), count=n)
            for name, n in names
        ]
        self.con.execute("create table event_names (theirs varchar, ours varchar)")
        rows = [[e.name, e.means] for e in self.report.events if e.means]
        if rows:
            self.con.executemany("insert into event_names values (?, ?)", rows)
        else:
            self.report.problems.append("None of the events is known. Say what they mean.")
        return bool(rows)

    def _read_values(self) -> None:
        """Create ``events_read``: numbers and times instead of text, and what is wrong."""
        named = ("select * exclude (theirs, ours) replace (ours as event_type), event_type as event "
                 "from events left join event_names on event_type = theirs")
        self.con.execute("create table events_read as " + typed_events(
            named, self._date_formats("events", "ts"), self._date_formats("events", "received_at")))
        self._report_bad_rows("events_read")

    def _report_bad_rows(self, table: str) -> None:
        for what, count, row, value in self._all(
            f"select problem.what, count(*), min(row), arg_min(problem.value, row) from {table} "
            "where problem is not null group by 1 order by 3"
        ):
            example = f"row {row:,}" + (f": '{value}'" if value else "")
            self.report.bad_rows.append(f"{n_of(count, 'row')} with {what} ({example}).")

    def _date_formats(self, table: str, column: str) -> list[str]:
        order = self.options.date_order or date_order(self.con, table, column)
        if order not in ("day_first", "month_first", None):
            self.report.unclear_date = order
            self.report.problems.append(f"Does '{order}' start with the day or with the month?")
        return date_formats(order)

    # --- Who is in which group? -----------------------------------------------
    def _find_members(self, assignments: Path | None) -> None:
        """Create ``members``: everybody in the experiment, their group, and since when."""
        report = self.report
        if assignments:
            self._read_assignments(assignments)
        else:
            if "variant" not in report.columns and not self._all("from known limit 1"):
                report.problems.append(
                    "Who is in which group? That can be a column, a second file with every user's "
                    "group, or come from the assignment service (`make sync-assignments`).")
            self.con.execute(
                "create table grouped as select user_id, variant as theirs, ts as since "
                "from events_read where variant is not null and problem is null")
        in_files = self._name_groups()
        # With groups of its own, a replacement starts from nothing.
        known = "false" if in_files and self.options.existing == "replace" else "true"
        self.con.execute(
            f"""
            create table members as
            with seen as (select user_id, min(ts) as first from events_read
                          where problem is null group by user_id),
            given as (
                select user_id, ours as variant, since, false as is_known
                from grouped join group_names using (theirs)
                -- A row from before the experiment doesn't put anybody into it.
                where $has_file or since >= $start or $start is null
                union all
                select user_id, variant, assigned_at, true from known where {known}
            )
            select
                user_id,
                arg_min(variant, not is_known)          as variant,
                count(distinct variant)                 as n_variants,
                bool_or(is_known)                       as is_known,
                -- If nobody knows since when: from the start of the experiment, or from the
                -- user's first event. (greatest() ignores what is NULL.)
                coalesce(min(since) filter (is_known), greatest(min(since), $start), any_value(first))
                                                        as assigned_at
            from given left join seen using (user_id)
            group by user_id
            """,
            {"start": self.start, "has_file": assignments is not None},
        )
        # Without a start date, the experiment started with its first user.
        self.start = self.start or self._all(
            "select date_trunc('day', min(assigned_at)) from members")[0][0]
        self.con.execute(
            "update members set assigned_at = ? where assigned_at is null", [self.start])
        report.first_day = self.start and self.start.date()
        report.last_day = self.end and (self.end - timedelta(microseconds=1)).date()
        n, example = self._all("select count(*), min(user_id) from members where n_variants > 1")[0]
        if n:
            report.bad_rows.append(
                f"{n_of(n, 'user')} in both groups (such as '{example}'). Leaving them out takes "
                "all their events with them.")

    def _read_assignments(self, path: Path) -> None:
        report, file = self.report, open_table(self.con, path)
        report.all_assignment_columns = list(file.columns)
        found = _recognize(file, ASSIGNMENT_COLUMNS, self.options.assignment_columns)
        report.assignment_columns = found
        for name, what in (("user_id", "the user"), ("variant", "the group")):
            if name not in found:
                report.problems.append(f"Which column of '{path.name}' is {what}?")
        self._read(file, "assignments", ASSIGNMENT_COLUMNS, found)
        self.con.execute(f"""
            create table assignments_read as
            select row, user_id, variant,
                read_time(assigned_at, {self._date_formats("assignments", "assigned_at")}) as since,
                {first_problem(_ASSIGNMENT_CHECKS)} as problem
            from assignments
        """)
        before = len(report.bad_rows)
        self._report_bad_rows("assignments_read")
        report.bad_rows[before:] = [f"'{path.name}': {text}" for text in report.bad_rows[before:]]
        self.con.execute(
            "create table grouped as select user_id, variant as theirs, since "
            "from assignments_read where variant is not null and problem is null")

    def _name_groups(self) -> bool:
        """Create ``group_names``: which of their groups is the control?"""
        names = self._all(
            "select theirs, count(distinct user_id) from grouped group by 1 order by 2 desc, 1")
        known = {name: group for group, others in _GROUPS.items() for name in others}
        means = {n: self.options.groups.get(n, known.get(_simple(n))) for n, _ in names[:100]}
        open_ = [n for n, group in means.items() if group is None]
        # Of two groups, it is enough to know one.
        rest = set(get_args(Variant)) - set(means.values())
        if len(names) == 2 and len(open_) == len(rest) == 1:
            means[open_[0]] = rest.pop()
        elif open_:
            self.report.problems.append(
                f"Which group is the control, and which the treatment? There are: "
                f"{', '.join(n for n, _ in names[:6])}{' …' if len(names) > 6 else ''}.")
        self.report.groups = [Found(name=n, means=means[n], count=c) for n, c in names[:100]]
        self.con.execute("create table group_names (theirs varchar, ours varchar)")
        for name, group in means.items():
            if group:
                self.con.execute("insert into group_names values (?, ?)", [name, group])
        return bool(names)

    # --- What gets written ----------------------------------------------------
    def _build_events(self) -> None:
        """Create the tables that are written, with everything a file may not have."""
        self.con.execute("""
            create table new_events as
            with usable as (
                select e.*, lag(ts) over (partition by user_id order by ts, row) as before
                from events_read e semi join (from members where n_variants = 1) using (user_id)
                where problem is null and event_type is not null
            ),
            -- A visit ends after 30 minutes without an event, and at midnight (see
            -- int_sessions.sql).
            visits as (
                select *,
                    max(case when before is null or ts > before + interval 30 minute
                               or ts::date > before::date then ts end)
                        over (partition by user_id order by ts, row rows unbounded preceding)
                        as visit_start,
                    row_number() over (partition by user_id, event, ts order by row) as nth
                from usable
            )
            select
                row,
                -- The same row gets the same id every time, so importing a file again
                -- adds nothing.
                coalesce(event_id, md5(concat_ws(chr(31), user_id, event, ts, nth))) as event_id,
                user_id,
                coalesce(session_id, md5(concat_ws(chr(31), user_id, visit_start)))  as session_id,
                event_type,
                page,
                case when event_type = 'purchase' then revenue end                   as revenue,
                ts,
                device_type,
                country,
                coalesce(is_bot, false)                                              as is_bot,
                received_at,
                load_time_ms,
                case when event_type = 'pageview' and $knows_errors
                    then coalesce(is_error, false) end                               as is_error,
                nth
            from visits
        """, {"knows_errors": "is_error" in self.report.columns})

        # Logs often contain an event twice, and then it has the same id.
        different, twice, example = self._all("""
            select count(*) filter (where n_different > 1), coalesce(sum(n - 1), 0),
                   min(event_id) filter (where n_different > 1)
            from (select event_id, count(*) as n, count(distinct (user_id, ts)) as n_different
                  from new_events group by event_id having count(*) > 1)
        """)[0]
        column = self.report.columns.get("event_id")
        if different:
            self.report.problems.append(
                f"Different events have the same id in column '{column}' (such as '{example}'). "
                "Choose another column for the event's id, or none.")
        elif twice:
            self.report.notes.append(
                f"{n_of(twice, 'row')} with the same id as another row. Each event counts once.")
        self.con.execute(
            "delete from new_events where row not in (select min(row) from new_events group by event_id)")
        if not column and (n := self._all("select count(*) from new_events where nth > 1")[0][0]):
            self.report.notes.append(
                f"{n_of(n, 'row')} with the same user, event and time as another row. Each one "
                "counts, because there is no column with an id.")
        self.con.execute("alter table new_events drop row; alter table new_events drop nth")

        self.con.execute("""
            create table new_assignments as
            select gen_random_uuid()::varchar as assignment_id, user_id, variant, assigned_at,
                   '{"imported": true}' as eligibility
            from members where n_variants = 1 and not is_known
        """)
        self.con.execute("""
            create table new_users as
            select user_id, arg_min(country, ts) as country, arg_min(device_type, ts) as device_type
            from new_events where country is not null or device_type is not null group by user_id
        """)

    def _count(self) -> None:
        report, columns = self.report, self.report.columns
        (
            report.n_control, report.n_treatment, report.n_events, report.n_earlier_events, too_late,
            report.first_event, report.last_event, purchases, unpaid, with_history, usual_ms,
        ) = self._all("""
            with placed as (
                select e.*, variant, ts < assigned_at as is_earlier, ts > $end as is_later,
                       not is_earlier and not is_later as is_inside,
                       ts < $start and ts >= $start::timestamp - interval 14 day as is_recent
                from new_events e join members using (user_id) where not is_bot
            )
            select
                count(distinct user_id) filter (where is_inside and variant = 'control'),
                count(distinct user_id) filter (where is_inside and variant = 'treatment'),
                count(*) filter (where is_inside), count(*) filter (where is_earlier),
                count(*) filter (where is_later),
                min(ts) filter (where is_inside), max(ts) filter (where is_inside),
                count(*) filter (where is_inside and event_type = 'purchase'),
                count(*) filter (where is_inside and event_type = 'purchase' and revenue is null),
                count(distinct user_id) filter (where is_recent),
                median(load_time_ms)
            from placed
        """, {"start": self.start, "end": self.end or datetime.max})[0]
        n_users = report.n_control + report.n_treatment
        if not n_users:
            if not report.problems:
                report.problems.append(self._why_nobody())
            return

        outside = self._all("select count(distinct user_id) from events_read "
                            "where user_id is not null and user_id not in (select user_id from members)")[0][0]
        if outside:
            report.notes.append(f"Left out: {n_of(outside, 'user')} without a group.")
        if too_late:
            report.notes.append(f"Not counted: {n_of(too_late, 'event')} from after the "
                                f"experiment's last day ({report.last_day}).")
        # When adding, the events of the others can be in the warehouse already.
        idle = self._all("select count(*) from members where n_variants = 1")[0][0] - n_users
        if idle and self.options.existing != "add":
            report.notes.append(f"Not counted: {n_of(idle, 'user')} with a group, but without an "
                                "event during the experiment. Results are per active user.")
        for other, count in self._count_shared_users():
            report.notes.append(f"Also in '{other}': {n_of(count, 'user')}. All events of a user "
                                "count for every experiment they are in.")
        check = srm.check(report.n_control, report.n_treatment, expected_split=self.split)
        if check.is_srm:
            report.notes.append(
                f"{check.observed_split:.1%} of the users are in the treatment group, but the "
                f"experiment is set to {self.split:.1%}. Unless that is corrected, the verdict "
                "will be \"invalid\".")
        if not purchases:
            report.notes.append("There are no purchases, so purchase rate, conversion rate and "
                                "revenue stay at zero.")
        elif "revenue" not in columns:
            report.notes.append("There is no column for revenue, so it stays at zero.")
        elif unpaid:
            report.notes.append(f"{n_of(unpaid, 'purchase')} without revenue: counted as a "
                                "purchase, with a revenue of zero.")
        if not {"load_time_ms", "is_error"} & set(columns):
            report.notes.append("Load times and errors are not in the file, so their metrics "
                                "will have no data.")
        if usual_ms is not None and usual_ms < 20:
            report.notes.append(f"Half of the pages load in less than {usual_ms:g} milliseconds. "
                                "If these are seconds, multiply them by 1,000 first.")
        if "session_id" not in columns:
            report.notes.append("There are no session ids. A visit ends after 30 minutes without "
                                "an event, and at midnight.")
        if purchases:
            report.notes.append(
                "CUPED uses the 14 days before the experiment. The file has events of "
                f"{n_of(with_history, 'user')} from then." if with_history else
                "There is nothing from before the experiment, so CUPED can't make it more precise.")

    def _count_shared_users(self) -> list[tuple[str, int]]:
        """How many of them are in which other experiment?"""
        members = self.con.execute("select user_id from members where n_variants = 1").df()
        with db.read_conn() as warehouse:
            warehouse.register("members", members)
            return warehouse.execute(
                "select experiment_id, count(*) from raw.assignments semi join members using (user_id) "
                "where experiment_id <> ? group by 1 order by 1", [self.report.experiment_id],
            ).fetchall()

    def _why_nobody(self) -> str:
        """No event is from a user in the experiment while it was running."""
        first, last = self._all("select min(ts), max(ts) from events_read where problem is null")[0]
        if first is None:
            return "None of the rows can be used."
        if self.start and (last < self.start or first > (self.end or last)):
            end = f"to {self.report.last_day}" if self.end else "on"
            return (f"The experiment runs from {self.report.first_day} {end}, but the events are "
                    f"from {first:%Y-%m-%d} to {last:%Y-%m-%d}. Set its first and last day.")
        return "None of the users in the file is in one of the groups. Do both use the same user ids?"


def _write(staging: _Staging, folder: Path) -> None:
    """All of it in one transaction."""
    report, options = staging.report, staging.options
    experiment_id = report.experiment_id
    events, assignments, users = (
        f"read_parquet('{folder}/{name}.parquet')"
        for name in ("new_events", "new_assignments", "new_users"))
    with experiment_change(experiment_id) as con:
        if options.existing == "replace":
            delete(con, experiment_id, keep_assignments=not report.groups)
        elif options.existing is None and _count_users_with_events(con, experiment_id):
            raise DataExistsError("somebody else has just loaded data for this experiment")
        clash = con.execute(
            f"select n.event_id from {events} n join raw.events e using (event_id) "
            "where n.user_id <> e.user_id or n.ts <> e.ts limit 1").fetchall()
        if clash:
            raise ImportProblem(
                f"The warehouse has another event with the id '{clash[0][0]}'. If ids start over "
                "in every file, choose no column for the event's id.")
        if options.existing == "replace":   # users of another experiment still have theirs
            con.execute(f"delete from raw.events where event_id in (select event_id from {events})")
        n_read = con.execute(f"select count(*) from {events}").fetchall()[0][0]
        n_events = con.execute(
            f"insert into raw.events by name select * from {events} anti join raw.events "
            "using (event_id)").fetchall()[0][0]
        n_users = con.execute(
            f"insert into raw.assignments by name select *, ? as experiment_id from {assignments} "
            "anti join (from raw.assignments where experiment_id = ?) using (user_id)",
            [experiment_id, experiment_id]).fetchall()[0][0]
        con.execute(
            f"insert into raw.user_covariates by name select * from {users} "
            "anti join raw.user_covariates using (user_id)")
        con.execute(
            "update raw.experiments set start_date = ?, end_date = ?, "
            "status = case status when 'draft' then 'running' else status end "
            "where experiment_id = ?", [staging.start, staging.end, experiment_id])
        record_version(con, experiment_id)
    report.saved = Saved(n_events=n_events, n_known_events=n_read - n_events, n_users=n_users)


def _count_users_with_events(con: duckdb.DuckDBPyConnection, experiment_id: str) -> int:
    return con.execute(
        "select count(distinct user_id) from raw.assignments semi join raw.events using (user_id) "
        "where experiment_id = ?", [experiment_id]).fetchall()[0][0]


def _recognize(
    file: TableFile, known: dict[str, list[str]], given: dict[str, str]
) -> dict[str, str]:
    """Which of their columns is which of ours?"""
    for column in given.values():
        if column and column not in file.columns:
            raise ImportProblem(
                f"'{file.path.name}' has no column '{column}'. It has: {', '.join(file.columns)}.")
    found = {ours: theirs for ours, theirs in given.items() if theirs}
    free = [c for c in file.columns if c not in found.values()]
    for ours, names in known.items():
        match = next((c for name in names for c in free if _simple(c) == name), None)
        if match and ours not in given:
            found[ours] = match
    return found


def _simple(name: str) -> str:
    """``properties.$Event_Name`` -> ``eventname``"""
    return re.sub("[^a-z0-9]", "", name.rpartition(".")[2].lower())


def typed_events(
    source: str, ts_formats: str = "null", received_formats: str = "null",
    more_checks: Sequence[tuple[str, str, str]] = (),
) -> str:
    """SQL for the events of ``source``, all text so far, with numbers and times, and with
    what is wrong with each (``problem``). Without formats, a time has to be ISO 8601."""
    return f"""
        with typed as (
            select
                * replace (
                    lower(device_type) as device_type,
                    upper(country) as country,
                    read_time(ts, {ts_formats}) as ts,
                    read_number(revenue) as revenue,
                    read_number(load_time_ms) as load_time_ms,
                    try_cast(is_error as boolean) as is_error,
                    try_cast(is_bot as boolean) as is_bot,
                    read_time(received_at, {received_formats}) as received_at
                ),
                ts as ts_text, revenue as revenue_text, load_time_ms as load_time_text,
                is_error as is_error_text, is_bot as is_bot_text, received_at as received_text
            from ({source})
        )
        select *, {first_problem([*more_checks, *_EVENT_CHECKS])} as problem from typed
    """


def first_problem(checks: Iterable[tuple[str, str, str]]) -> str:
    """SQL for what is wrong with a row, and the value to show for it. NULL: nothing."""
    cases = (f"when {wrong} then {{'what': '{what}', 'value': {value}}}" for what, wrong, value in checks)
    return f"case {' '.join(cases)} end"


def n_of(count: int, what: str) -> str:
    return f"{count:,} {what}{'' if count == 1 else 's'}"
