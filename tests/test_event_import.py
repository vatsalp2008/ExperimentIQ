"""Real events from files: what is recognized, what is refused, and what gets written."""
import gzip
import json
from datetime import date, datetime

import duckdb
import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

import analysis
import cli
import db
import event_import
from config import DEMO_EXPERIMENT_ID, DUCKDB_PATH, ROOT
from dbt_build import DbtBuildError, run_dbt_build
from event_import import ImportOptions, ImportProblem, NotReady
from experiment_data import DataExistsError
from table_files import VALUE_MACROS, UnreadableFile, date_formats, open_table


@pytest.fixture
def ask(tmp_path, monkeypatch):
    """A warehouse with two experiments but no data, and a function that queries it."""
    path = tmp_path / "import.duckdb"
    with duckdb.connect(str(path)) as con:
        con.execute((ROOT / "warehouse" / "schema.sql").read_text())
        con.execute("insert into raw.experiments by name select unnest(['exp', 'other']) as "
                    "experiment_id, 'T' as name, 'ctr' as primary_metric, 0.5 as traffic_split, "
                    "0.1 as min_effect, 'draft' as status")
    monkeypatch.setattr(db, "DUCKDB_PATH", path)

    def ask(sql):
        with db.read_conn() as con:
            return con.execute(sql).fetchall()
    return ask


@pytest.fixture
def file(tmp_path):
    def write(text, name="events.csv"):
        path = tmp_path / name
        path.write_text(text, errors="surrogateescape")
        return path
    return write


def _check(events, assignments=None, /, **options):
    return event_import.check("exp", events, assignments, ImportOptions(**options))


def _load(events, assignments=None, /, **options):
    return event_import.load("exp", events, assignments, ImportOptions(**options))


def _everything(ask):
    return [ask(f"from raw.{table} order by all")
            for table in ("events", "assignments", "user_covariates", "experiments", "experiment_versions")]


# --- Reading files ------------------------------------------------------------
FORMATS = {
    "events.csv": "header", "events.TXT": "format csv, header, delim ';'",
    "events.tsv": "format csv, header, delim '\t'", "events.csv.gz": "header, compression gzip",
    "events.parquet": "format parquet", "events.json": "array true", "events.jsonl": "format json",
    "events.ndjson.gz": "format json, compression gzip",
    "1's [new] events*?.csv": "header",     # not a pattern that matches other files
}


@pytest.mark.parametrize("name", FORMATS)
def test_every_kind_of_file_gives_the_same_table(name, tmp_path):
    """With the values as they are written: 007 stays 007, and an id keeps its capitals."""
    (tmp_path / "1's n events 2.csv").write_text("another,file\n1,2\n")
    with duckdb.connect() as con:
        con.execute("create table t as select * from (values "
                    "('007', 'A0EEBC99-9C0B-4EF8-BB6D-6BB9BD380A11', timestamp '2026-06-01 10:00', 1.5), "
                    "('8', 'say \"hi\"; or,\tor' || chr(10) || 'not', null, null)) v(\"the user\", id, moment, amount)")
        con.execute(f"copy t to '{str(tmp_path / name).replace("'", "''")}' ({FORMATS[name]})")
        table = open_table(con, tmp_path / name)
        assert list(table.columns) == ["the user", "id", "moment", "amount"]
        table.copy_to(con, "copy", {f"v{i}": sql for i, sql in enumerate(table.columns.values())})
        assert con.execute("from copy order by row").fetchall() == [
            (1, "007", "A0EEBC99-9C0B-4EF8-BB6D-6BB9BD380A11", "2026-06-01 10:00:00", "1.5"),
            (2, "8", 'say "hi"; or,\tor\nnot', None, None),
        ]


@pytest.mark.parametrize("text, columns, rows", [
    ("\ufeffuser,event\r\na,b\r\n\r\nc,d", ["user", "event"], [("a", "b"), ("c", "d")]),     # Excel
    ("user, user,,x\na,b,c,d\n", ["user", "user (2)", "column 3", "x"], [("a", "b", "c", "d")]),
    ('"the, user"|"say ""hi"""\na|b,c\n', ["the, user", 'say "hi"'], [("a", "b,c")]),
    ("user\na\nb\n", ["user"], [("a",), ("b",)]),
])
def test_a_csv_file_can_look_odd(tmp_path, text, columns, rows):
    (tmp_path / "odd.csv").write_bytes(text.encode())
    with duckdb.connect() as con:
        table = open_table(con, tmp_path / "odd.csv")
        assert list(table.columns) == columns
        table.copy_to(con, "copy", {f"v{i}": sql for i, sql in enumerate(table.columns.values())})
        assert con.execute("select * exclude (row) from copy order by row").fetchall() == rows
        assert table.broken_lines(con) is None


def test_values_inside_objects_get_columns_of_their_own(ask, file, tmp_path):
    """The way Segment and others export events."""
    rows = [{"anonymousId": user, "event": event, "messageId": f"AB-{i}", "timestamp": "2026-06-01T10:00:00Z",
             "properties": {"variant": group, "revenue": revenue, "tags": ["x"]}}
            for i, (user, event, group, revenue) in enumerate([
                ("ann", "Order Completed", "control", 20.5), ("bob", "Product Added", "treatment", None)])]
    lines = file("\n".join(map(json.dumps, rows)), "events.jsonl")
    with duckdb.connect() as con:
        con.execute(f"copy (from '{lines}') to '{tmp_path}/events.parquet'")
    for path in (lines, tmp_path / "events.parquet"):
        report = _check(path)
        assert report.ready, report
        assert report.columns == {
            "user_id": "anonymousId", "event_type": "event", "ts": "timestamp", "event_id": "messageId",
            "variant": "properties.variant", "revenue": "properties.revenue"}
    _load(path)
    assert ask("select event_id, revenue from raw.events order by 1") == [("AB-0", 20.5), ("AB-1", None)]


@pytest.mark.parametrize("name, content, problem", [
    ("events.xlsx", b"PK", "not a CSV, Parquet or JSON file"),
    ("events", b"user,event", "not a CSV, Parquet or JSON file"),
    ("events.csv", b"", "is empty"),
    ("events.csv", b"\nuser,event\na,b\n", "starts with an empty line"),
    ("events.csv", b"PK\x03\x04\0\0", "is not a text file"),
    ("events.csv", "user,event\n".encode("utf-16"), "is not a text file in UTF-8"),
    ("events.csv.gz", b"user,event", "can't be read"),
    ("events.csv.gz", gzip.compress(b"user,event" * 99)[:-20], "can't be read"),
    ("events.json", b'{"user": ', "can't be read"),
    ("events.parquet", b"user,event", "can't be read"),
])
def test_a_file_without_a_table_is_refused(ask, tmp_path, name, content, problem):
    (tmp_path / name).write_bytes(content)
    with pytest.raises(UnreadableFile, match=f"^'{name}'.*{problem}"):
        _check(tmp_path / name)


@pytest.mark.parametrize("text, time", {
    "2026-06-01": "2026-06-01 00:00:00", "2026-06-01 10:00:00.5": "2026-06-01 10:00:00.5",
    "2026-06-01T10:00:00Z": "2026-06-01 10:00:00", "2026-06-01T10:00:00+02:00": "2026-06-01 08:00:00",
    # Since 1970, in seconds, milliseconds, microseconds and nanoseconds.
    "1780308000": "2026-06-01 10:00:00", "1780308000.25": "2026-06-01 10:00:00.25",
    "1780308000000": "2026-06-01 10:00:00", "1780308000000000": "2026-06-01 10:00:00",
    "1780308000000000000": "2026-06-01 10:00:00",
    "20260601": "2026-06-01 00:00:00", "202606011000": "2026-06-01 10:00:00",
    "20260601100005": "2026-06-01 10:00:05",
    "6/1/2026": "2026-06-01 00:00:00", "06/01/26 2:03 PM": "2026-06-01 14:03:00",
    "6-1-2026 14:03": "2026-06-01 14:03:00", "6.1.2026 2:03:04 am": "2026-06-01 02:03:04",
    # A number that lost its digits, a date that doesn't exist, and years that make no sense.
    "2.0160303e+13": None, "13/13/2026": None, "2026-02-30": None, "1999-12-31": None,
    "42": None, "soon": None,
}.items())
def test_times_come_in_many_ways(text, time):
    with duckdb.connect() as con:
        con.execute("set TimeZone = 'UTC'")
        con.execute(VALUE_MACROS)
        read = con.execute("select read_time(?, ?)", [text, date_formats("month_first")]).fetchone()[0]
    assert read == (datetime.fromisoformat(time) if time else None)


@pytest.mark.parametrize("dates, order, first", [
    (["1/6/2026", "13/6/2026"], None, date(2026, 6, 1)),        # no 13th month: the day is first
    (["6/1/2026", "6/13/2026"], None, date(2026, 6, 1)),
    (["1/6/2026", "2/6/2026"], "day_first", date(2026, 6, 1)),
    (["1/6/2026", "2/6/2026"], "month_first", date(2026, 1, 6)),
    (["1/6/2026", "2/6/2026"], None, None),                     # both are possible
])
def test_day_or_month_first(ask, file, dates, order, first):
    path = file("user,event,date,group\n" + "".join(f"u{i},view,{d},{g}\n" for i, (d, g) in
                                                    enumerate(zip(dates, "AB"))))
    report = _check(path, date_order=order)
    assert report.ready == (first is not None) and report.first_day == (first or report.first_day)
    if not first:
        assert report.unclear_date == "1/6/2026"
        assert report.problems == ["Does '1/6/2026' start with the day or with the month?"]


# --- What is written ----------------------------------------------------------
SHOP = """\
visitor,event name,timestamp,group,amount,device,country,is_error
ann,Page Viewed,2026-06-01 23:50:00,A,,Mobile,na,
ann,order_completed,2026-06-02 00:10:00,,20,Mobile,na,
bob,page_view,2026-06-02T12:00:00+02:00,B,,NA,us,true
bob,add_to_cart,2026-06-02 10:30:00,B,99,,us,
bob,scroll,2026-06-02 10:31:00,B,,,us,
bob,page_view,2026-06-02 11:00:01,B,,,us,no
"""


def test_a_file_becomes_the_same_as_any_other_data(ask, file):
    report = _load(file(SHOP))
    assert [(e.name, e.means, e.count) for e in report.events] == [
        ("page_view", "pageview", 2), ("Page Viewed", "pageview", 1), ("add_to_cart", "add_to_cart", 1),
        ("order_completed", "purchase", 1), ("scroll", None, 1)]
    assert [(g.name, g.means, g.count) for g in report.groups] == [
        ("A", "control", 1), ("B", "treatment", 1)]
    assert (report.n_rows, report.n_events, report.n_control, report.n_treatment) == (6, 5, 1, 1)
    assert (report.saved.n_events, report.saved.n_known_events, report.saved.n_users) == (5, 0, 2)

    assert ask("select user_id, event_type, ts::varchar, revenue, device_type, country, is_error, is_bot, "
               "received_at from raw.events order by ts") == [
        ("ann", "pageview", "2026-06-01 23:50:00", None, "mobile", "NA", False, False, None),   # Namibia
        ("ann", "purchase", "2026-06-02 00:10:00", 20.0, "mobile", "NA", None, False, None),
        ("bob", "pageview", "2026-06-02 10:00:00", None, None, "US", True, False, None),
        ("bob", "add_to_cart", "2026-06-02 10:30:00", None, None, "US", None, False, None),
        ("bob", "pageview", "2026-06-02 11:00:01", None, None, "US", False, False, None),
    ]
    # A visit ends at midnight, and after more than 30 minutes without an event.
    assert ask("select user_id, count(*) from raw.events group by user_id, session_id order by 1, min(ts)") == [
        ("ann", 1), ("ann", 1), ("bob", 2), ("bob", 1)]
    assert ask("select experiment_id, user_id, variant, assigned_at::varchar, eligibility from raw.assignments "
               "order by user_id") == [
        ("exp", "ann", "control", "2026-06-01 23:50:00", '{"imported": true}'),
        ("exp", "bob", "treatment", "2026-06-02 10:00:00", '{"imported": true}')]
    assert ask("select user_id, country, device_type, pre_exp_revenue from raw.user_covariates order by 1") == [
        ("ann", "NA", "mobile", None), ("bob", "US", None, None)]
    assert ask("select experiment_id, status, start_date::varchar, end_date from raw.experiments order by 1") == [
        ("exp", "running", "2026-06-01 00:00:00", None), ("other", "draft", None, None)]
    assert ask("select experiment_id, version, status from raw.experiment_versions") == [("exp", 1, "running")]


def test_what_the_file_says_is_used(ask, file):
    """Session ids, event ids, bots, arrival times and load times, if it has them."""
    path = file("user,event,time,variant,session_id,event_id,bot,received_at,load_time,url\n"
                "ann,view,2026-06-01 10:00:00,control,s1,e1,no,2026-06-01 12:00:00,812.5,/home\n"
                "ann,click,2026-06-01 15:00:00,control,s1,e2,,,,\n"
                "bob,view,2026-06-01 10:00:00,treatment,s2,e3,1,2026-06-03 12:00:00,700,/home\n"
                "cat,view,2026-06-01 11:00:00,treatment,s3,e4,0,2026-06-01 12:00:00,900,/home\n")
    report = _load(path)
    assert ask("select event_id, session_id, is_bot, received_at::varchar, load_time_ms, is_error, page "
               "from raw.events order by 1") == [
        ("e1", "s1", False, "2026-06-01 12:00:00", 812.5, None, "/home"),
        ("e2", "s1", False, None, None, None, None),
        ("e3", "s2", True, "2026-06-03 12:00:00", 700.0, None, "/home"),
        ("e4", "s3", False, "2026-06-01 12:00:00", 900.0, None, "/home")]
    assert report.n_treatment == 1                  # a bot doesn't count


def test_the_days_of_the_experiment(ask, file):
    """What is before the first day is history, and nothing after the last one counts."""
    path = file("user,event,time,variant\n"
                "ann,view,2026-05-20,control\nann,view,2026-06-02,control\nann,view,2026-06-05,control\n"
                "bob,view,2026-06-03,treatment\nbob,view,2026-06-04 00:00:01,treatment\n"
                "old,view,2026-05-20,control\n")       # never came back
    report = _load(path, first_day="2026-06-02", last_day="2026-06-03")
    assert (report.n_events, report.n_earlier_events) == (2, 1)
    assert (report.first_day, report.last_day) == (date(2026, 6, 2), date(2026, 6, 3))
    assert any(n.startswith("Not counted: 2 events from after the experiment's last day (2026-06-03)")
               for n in report.notes)
    assert ask("select user_id, assigned_at::varchar from raw.assignments order by 1") == [
        ("ann", "2026-06-02 00:00:00"), ("bob", "2026-06-03 00:00:00")]
    assert ask("select start_date::varchar, end_date::varchar from raw.experiments where experiment_id = 'exp'"
               ) == [("2026-06-02 00:00:00", "2026-06-04 00:00:00")]
    assert ask("select count(*) from raw.events") == [(5,)]     # all of them are kept


@pytest.mark.parametrize("first_day, last_day, period", [
    ("2026-07-01", None, "from 2026-07-01 on"), ("2026-05-01", "2026-05-09", "from 2026-05-01 to 2026-05-09"),
])
def test_days_that_dont_fit_are_explained(ask, file, first_day, last_day, period):
    report = _check(file(SHOP), first_day=first_day, last_day=last_day)
    assert report.problems == [f"The experiment runs {period}, but the events are from 2026-06-01 to "
                               "2026-06-02. Set its first and last day."]


# --- Names --------------------------------------------------------------------
@pytest.mark.parametrize("header, ours", [
    ("user_pseudo_id,event_name,event_timestamp,variation", "user_id event_type ts variant"),
    ("distinct_id,event,time,$insert_id,bucket", "user_id event_type ts event_id variant"),
    ("Customer ID,Action,Date,Test group,Order value,Platform",
     "user_id event_type ts variant revenue device_type"),
    # The best name wins, wherever it is.
    ("id,type,date,timestamp,user_id,group,value", "event_id event_type - ts user_id variant revenue"),
])
def test_common_names_are_recognized(ask, file, header, ours):
    report = _check(file(header + "\n" + "1," * header.count(",") + "1\n"))
    assert report.columns == {o: theirs for o, theirs in zip(ours.split(), header.split(",")) if o != "-"}


def test_names_can_be_given(ask, file):
    path = file("session_id,what,when,bucket,id\n"
                "1,start,2026-06-01,blue,1\n2,start,2026-06-01,green,1\n3,start,2026-06-02,red,1\n"
                "1,done,2026-06-01,blue,2\n")
    report = _check(path)
    assert report.problems == ["Which column is the user?", "Which column is the event's name?",
                               "Which column is the time?"]
    columns = {"user_id": "session_id", "session_id": "session_id", "event_type": "what", "ts": "when"}
    report = _check(path, columns=columns)
    assert report.problems == ["None of the events is known. Say what they mean."]
    events = {"start": "pageview", "done": "purchase"}
    report = _check(path, columns=columns, events=events)
    assert report.problems == [
        "Which group is the control, and which the treatment? There are: blue, green, red."]
    groups = {"blue": "control", "green": "treatment", "red": ""}
    report = _check(path, columns=columns, events=events, groups=groups)
    assert report.problems == [
        "Different events have the same id in column 'id' (such as '1'). Choose another column for "
        "the event's id, or none."]
    _load(path, columns={**columns, "event_id": ""}, events=events, groups=groups)
    assert ask("select user_id, session_id, event_type from raw.events order by 1, 3") == [
        ("1", "1", "pageview"), ("1", "1", "purchase"), ("2", "2", "pageview")]


def test_a_wrong_name_is_an_error(ask, file):
    with pytest.raises(ImportProblem, match="'events.csv' has no column 'usr'. It has: visitor, event name"):
        _check(file(SHOP), columns={"user_id": "usr"})
    with pytest.raises(ImportProblem, match="unknown experiment 'nope'"):
        event_import.check("nope", file(SHOP))
    for wrong in ({"columns": {"usr": "visitor"}}, {"events": {"scroll": "swipe"}},
                  {"groups": {"A": "c"}}, {"colums": {}}):
        with pytest.raises(ValueError):
            ImportOptions(**wrong)


def test_a_column_full_of_different_values_is_no_event_name(ask, file):
    path = file("user,event,time,group\n" + "".join(f"u,e{i},2026-06-01,A\n" for i in range(1001)))
    assert _check(path).problems == [
        "Column 'event' has 1,001 different event names. Is it really the event's name?"]


# --- Groups -------------------------------------------------------------------
def test_of_two_groups_one_known_name_is_enough(ask, file):
    rows = "user,event,time,group\n1,view,2026-06-01,{}\n2,view,2026-06-01,{}\n"
    means = lambda a, b, **options: {g.name: g.means for g in _check(file(rows.format(a, b)), **options).groups}  # noqa: E731
    assert means("control", "green") == {"control": "control", "green": "treatment"}
    assert means("blue", "Variant") == {"blue": "control", "Variant": "treatment"}
    assert means("blue", "green", groups={"green": "control"}) == {"blue": "treatment", "green": "control"}
    assert means("blue", "green") == {"blue": None, "green": None}


EVENTS_ONLY = """\
user,event,time
ann,view,2026-06-01 10:00:00
ann,view,2026-06-03 10:00:00
bob,view,2026-06-02 10:00:00
cat,view,2026-06-02 11:00:00
"""


@pytest.mark.parametrize("groups, since", [
    ("user_id,variant,assigned_at\nann,A,2026-06-02\nbob,B,2026-06-01\ndan,B,2026-06-01\n",
     {"ann": "2026-06-02", "bob": "2026-06-01", "dan": "2026-06-01"}),
    # Without a time: since their first event, or for dan, since the experiment started.
    ("id;group\nann;A\nbob;B\ndan;B\n",
     {"ann": "2026-06-01 10:00:00", "bob": "2026-06-02 10:00:00", "dan": "2026-06-01"}),
])
def test_groups_can_come_from_a_second_file(ask, file, groups, since):
    report = _load(file(EVENTS_ONLY), file(groups, "groups.csv"))
    assert ask("select user_id, assigned_at from raw.assignments order by 1") == [
        (user, datetime.fromisoformat(time)) for user, time in since.items()]
    assert (report.n_control, report.n_treatment) == (1, 1)
    assert "Left out: 1 user without a group." in report.notes
    assert any(n.startswith("Not counted: 1 user with a group, but without an event") for n in report.notes)
    assert ask("select distinct user_id from raw.events order by 1") == [("ann",), ("bob",)]


def test_nobody_takes_part_before_the_first_day(ask, file):
    """Whatever the second file says. And nobody before their own time."""
    groups = file("user,variant,time\nann,A,2026-05-01\nbob,B,2026-06-02 12:00:00\ncat,B,2026-06-02\n", "groups.csv")
    report = _load(file(EVENTS_ONLY), groups, first_day="2026-06-02")
    assert ask("select user_id, assigned_at::varchar from raw.assignments order by 1") == [
        ("ann", "2026-06-02 00:00:00"), ("bob", "2026-06-02 12:00:00"), ("cat", "2026-06-02 00:00:00")]
    assert (report.n_events, report.n_earlier_events) == (2, 2)


def test_groups_can_come_from_the_assignment_service(ask, file):
    with db.write_conn() as con:
        con.execute("insert into raw.assignments by name select unnest(['x1', 'x2']) as assignment_id, 'exp' as "
                    "experiment_id, unnest(['ann', 'bob']) as user_id, unnest(['treatment', 'control']) as "
                    "variant, unnest([timestamp '2026-06-02 12:00', timestamp '2026-06-02']) as assigned_at, "
                    "'{\"country\": \"US\"}' as eligibility")
    before = ask("from raw.assignments")
    report = _load(file(EVENTS_ONLY))       # assigned users without events are no data yet
    assert (report.n_control, report.n_treatment, report.n_earlier_events) == (1, 1, 1)
    assert ask("from raw.assignments") == before
    # It knows best since when somebody takes part.
    with_groups = file("user,event,time,group\nann,view,2026-06-02 11:00,B\nann,view,2026-06-04,B\n", "more.csv")
    assert _check(with_groups, existing="add").n_earlier_events == 1
    # A replacement keeps them as well, unless the file has groups of its own.
    _load(file(EVENTS_ONLY), existing="replace")
    assert ask("from raw.assignments") == before
    _load(file(EVENTS_ONLY), file("user,variant\nann,A\nbob,B\n", "groups.csv"), existing="replace")
    assert ask("select user_id, variant from raw.assignments order by 1") == [
        ("ann", "control"), ("bob", "treatment")]


@pytest.mark.parametrize("groups, problem", [
    (None, "Who is in which group? That can be a column, a second file"),
    ("user,variant\nx,A\ny,B\n", "None of the users in the file is in one of the groups. Do both use the same"),
    ("user,variant\nann,A\nbob,B\n,A\n", "1 row with no user (row 3)"),
    ("user,variant,time\nann,A,2026-06-01\nbob,B,noon\n", "1 row with a time that can't be read (row 2: 'noon')"),
    ("who,what\nann,A\n", "Which column of 'groups.csv' is the user?"),
])
def test_groups_that_dont_work_are_explained(ask, file, groups, problem):
    report = _check(file(EVENTS_ONLY), groups and file(groups, "groups.csv"))
    assert not report.ready
    assert any(problem in text for text in report.problems + report.bad_rows), report


# --- Rows with problems -------------------------------------------------------
GOOD = ("user,event,time,variant,revenue,load_time_ms,is_error,is_bot,received_at\n"
        "ann,view,2026-06-01,control,,,,,\nbob,view,2026-06-01,treatment,,,,,\n")


@pytest.mark.parametrize("row, problem", [
    (",view,2026-06-01,control,,,,,", "1 row with no user (row 3)."),
    ("cat,,2026-06-01,control,,,,,", "1 row with no event name (row 3)."),
    ("cat,view,,control,,,,,", "1 row with no time (row 3)."),
    ("cat,view,soon,control,,,,,", "1 row with a time that can't be read (row 3: 'soon')."),
    ("cat,purchase,2026-06-01,control,20 EUR,,,,",
     "1 row with a revenue that is not a number (row 3: '20 EUR')."),
    ("cat,view,2026-06-01,control,,fast,,,",
     "1 row with a load time that is not a number of milliseconds (row 3: 'fast')."),
    ("cat,view,2026-06-01,control,,-5,,,",
     "1 row with a load time that is not a number of milliseconds (row 3: '-5')."),
    ("cat,view,2026-06-01,control,,,maybe,,",
     "1 row with a failed page that is neither yes nor no (row 3: 'maybe')."),
    ("cat,view,2026-06-01,control,,,,maybe,", "1 row with a bot that is neither yes nor no (row 3: 'maybe')."),
    ("cat,view,2026-06-01,control,,,,,later", "1 row with an arrival time that can't be read (row 3: 'later')."),
    ("cat,view,2026-06-01", "1 line of 'events.csv' can't be read (line 4: Expected Number of Columns: 9 Found: 3)."),
    ("Jos\udce9,view,2026-06-01,control,,,,,", "1 line of 'events.csv' can't be read (line 4: Invalid unicode "
     "(byte sequence mismatch) detected. This file is not utf-8 encoded)."),
    ("bob,view,2026-06-02,control,,,,,",
     "1 user in both groups (such as 'bob'). Leaving them out takes all their events with them."),
])
def test_bad_rows_are_named_and_can_be_left_out(ask, file, row, problem):
    before = _everything(ask)
    path = file(GOOD + row + "\n" + "cat,click,2026-06-03,control,,,,,\n")
    report = _check(path)
    assert report.bad_rows == [problem] and not report.problems and not report.ready
    with pytest.raises(NotReady, match="^1 (row|line|user) "):
        _load(path)
    assert _everything(ask) == before
    assert _load(path, skip_bad_rows=True).bad_rows == [problem]
    everybody = [("ann",), ("bob",), ("cat",)]      # with one good row each
    if "both groups" in problem:
        everybody.remove(("bob",))
    for table in ("events", "assignments"):
        assert ask(f"select user_id from raw.{table} order by 1") == everybody


def test_what_doesnt_matter_is_no_problem(ask, file):
    """A revenue that only purchases have, and the ways to write that there is nothing."""
    path = file(GOOD + "cat,view,2026-06-01,control,free,NA,N/A,null,\n"
                "cat,purchase,2026-06-01,control,NaN,,,,\n" "\n")
    report = _load(path)
    assert report.n_events == 4
    assert "1 purchase without revenue: counted as a purchase, with a revenue of zero." in report.notes


def test_nothing_usable_is_a_problem(ask, file):
    header = GOOD.splitlines()[0] + "\n"
    assert _check(file(header)).problems == ["There are no rows in 'events.csv'."]
    only_bad = _check(file(header + "ann,view,soon,control,,,,,\n"), skip_bad_rows=True)
    assert only_bad.problems == ["None of the rows can be used."]


@pytest.mark.parametrize("text, note", [
    (GOOD, "There are no purchases"), (GOOD, "There are no session ids"),
    (GOOD.replace(",,,,,", ",,0.8,,,"), "Half of the pages load in less than 0.8 milliseconds"),
    (GOOD.replace("revenue", "x").replace("view", "buy"), "There is no column for revenue"),
    (GOOD.replace("view", "buy"), "There is nothing from before the experiment, so CUPED"),
    (GOOD + "ann,buy,2026-05-30,control,5,,,,\nann,buy,2026-06-01,control,5,,,,\n",
     "CUPED uses the 14 days before the experiment. The file has events of 1 user from then."),
    (GOOD.replace("load_time_ms,is_error", "x,y"), "Load times and errors are not in the file"),
    (GOOD + "".join(f"u{i},view,2026-06-01,control,,,,,\n" for i in range(50)),
     '1.9% of the users are in the treatment group, but the experiment is set to 50.0%'),
])
def test_what_will_be_missing_is_said_before(ask, file, text, note):
    report = _check(file(text), first_day="2026-06-01")
    assert report.ready and any(n.startswith(note) for n in report.notes), report


# --- More than one import -----------------------------------------------------
def test_importing_twice_adds_nothing(ask, file):
    """The events have no ids here, so this needs ids that follow from the events."""
    _load(file(SHOP))
    before = _everything(ask)
    with pytest.raises(NotReady, match="already has data of 2 users. Add to it, or replace it"):
        _load(file(SHOP))
    saved = _load(file(SHOP), existing="add").saved
    assert (saved.n_events, saved.n_known_events, saved.n_users) == (0, 5, 0)
    assert _everything(ask) == before
    # The same file after another day: only what is new is added.
    more = SHOP + "ann,page_view,2026-06-03 09:00:00,A,,,,\ncat,page_view,2026-06-03 09:00:00,B,,,,\n"
    saved = _load(file(more), existing="add").saved
    assert (saved.n_events, saved.n_known_events, saved.n_users) == (2, 5, 1)
    assert ask("select count(*), count(distinct event_id) from raw.events") == [(7, 7)]
    # Who is missing in the new file may have events in the warehouse, so that is not worth a note.
    only_ann = _check(file("visitor,event,time,group\nann,view,2026-06-04,A\n"), existing="add")
    assert only_ann.ready and not [n for n in only_ann.notes if n.startswith("Not counted")]
    # Somebody's group can't change in between.
    moved = _check(file("visitor,event,time,group\nann,view,2026-06-04,B\nbob,view,2026-06-04,B\n"), existing="add")
    assert moved.bad_rows[0].startswith("1 user in both groups (such as 'ann')")


def test_an_event_with_an_id_counts_once(ask, file):
    row = "ann,view,2026-06-01,A"
    without = _load(file(f"user,event,time,group\n{row}\n{row}\nbob,view,2026-06-01,B\n"))
    assert without.saved.n_events == 3
    assert "1 row with the same user, event and time as another row. Each one counts" in " ".join(without.notes)
    with_ids = _load(file(f"user,event,time,group,id\n{row},e1\n{row},e1\nbob,view,2026-06-01,B,e2\n"),
                     existing="replace")
    assert with_ids.saved.n_events == 2
    assert "1 row with the same id as another row. Each event counts once." in with_ids.notes


def test_replacing_keeps_what_belongs_to_other_experiments(ask, file):
    _load(file(SHOP))
    with db.write_conn() as con:        # ann is in the other one too, and has an event there
        con.execute("insert into raw.assignments by name select 'o1' as assignment_id, 'other' as experiment_id, "
                    "'ann' as user_id, 'control' as variant, timestamp '2026-05-01' as assigned_at")
        con.execute("insert into raw.events by name select 'o2' as event_id, 'ann' as user_id, 'click' as "
                    "event_type, timestamp '2026-05-02' as ts, false as is_bot")
    new = file("user,event,time,group,device\nann,Page Viewed,2026-06-01 23:50:00,A,Tablet\n"
               "cat,view,2026-06-02,B,\n")
    report = _load(new, existing="replace")
    assert ("Also in 'other': 1 user. All events of a user count for every experiment they are in."
            in report.notes)
    assert ask("select experiment_id, user_id from raw.assignments order by all") == [
        ("exp", "ann"), ("exp", "cat"), ("other", "ann")]
    assert ask("select user_id, count(*) from raw.events where event_id <> 'o2' group by 1 order by 1") == [
        ("ann", 2), ("cat", 1)]     # bob was only in this experiment
    assert ask("select device_type from raw.events where event_type = 'pageview' order by ts") == [
        ("tablet",), (None,)]       # the corrected version of ann's visit
    assert ask("select count(*) from raw.events where event_id = 'o2'") == [(1,)]


@pytest.mark.parametrize("existing", ["add", "replace"])
def test_ids_that_start_over_in_every_file_are_noticed(ask, file, existing):
    """Otherwise the new events would be taken for the old ones, and be missing."""
    rows = "user,event,time,group,id\n{},view,2026-06-0{},A,1\n{},view,2026-06-01,B,2\n"
    with db.write_conn() as con:
        con.execute("insert into raw.events by name select '1' as event_id, 'eve' as user_id, "
                    "timestamp '2026-06-01' as ts")
    _load(file(rows.format("ann", 1, "bob").replace(",1\n", ",7\n").replace(",2\n", ",8\n")))
    before = _everything(ask)
    with pytest.raises(ImportProblem, match="another event with the id '1'"):
        _load(file(rows.format("ann", 1, "bob")), existing=existing)
    assert _everything(ask) == before


def test_it_is_everything_or_nothing(ask, file, monkeypatch):
    _load(file(SHOP))
    before = _everything(ask)

    def fail(*_):
        raise RuntimeError("the last step failed")

    monkeypatch.setattr(event_import, "record_version", fail)
    with pytest.raises(RuntimeError):
        _load(file(SHOP.replace("ann", "cat")), existing="replace")
    assert _everything(ask) == before


def test_somebody_else_can_be_faster(ask, file, monkeypatch):
    """Data that arrives between the check and the writing isn't mixed with this."""
    write = event_import._write

    def late(staging, folder):
        monkeypatch.setattr(event_import, "_write", write)
        _load(file(SHOP.replace("ann", "cat"), "faster.csv"))
        write(staging, folder)

    monkeypatch.setattr(event_import, "_write", late)
    with pytest.raises(DataExistsError):
        _load(file(SHOP))
    assert ask("select distinct user_id from raw.events order by 1") == [("bob",), ("cat",)]


def test_an_assignment_that_arrives_meanwhile_stays(ask, file, monkeypatch):
    """Somebody can be in an experiment only once."""
    write = event_import._write

    def late(staging, folder):
        with db.write_conn() as con:
            con.execute("insert into raw.assignments by name select 'x1' as assignment_id, 'exp' as experiment_id, "
                        "'ann' as user_id, 'control' as variant, timestamp '2026-06-01' as assigned_at")
        write(staging, folder)

    monkeypatch.setattr(event_import, "_write", late)
    assert _load(file(SHOP)).saved.n_users == 1
    assert ask("select user_id, assigned_at::varchar from raw.assignments order by 1") == [
        ("ann", "2026-06-01 00:00:00"), ("bob", "2026-06-02 10:00:00")]


# --- From end to end ----------------------------------------------------------
def _results():
    """To nine digits: the last ones depend on the order in which DuckDB adds up."""
    result, readout = analysis.analyze_experiment(), analysis.sequential_readout()
    return {
        "users": (result.n_control, result.n_treatment), "decision": result.decision,
        "metrics": {m.metric.name: (m.role, m.change, m.cuped is not None, *(f"{x:.9g}" for x in (
            m.baseline, m.treated, m.test.estimate, m.test.ci_lower, m.test.p_value, m.adjusted_p_value)))
            for m in result.metrics},
        "days": [(d.date, d.n_users, f"{d.p_value:.9g}") for d in readout.days],
        "stops": (readout.peeking_stop, readout.planned_stop, readout.always_valid_stop),
    }


def test_an_exported_experiment_gives_the_same_results(warehouse, tmp_path, monkeypatch):
    """The demo as another company might export it, with the history in the same file."""
    path = tmp_path / "events.csv.gz"
    with duckdb.connect(str(DUCKDB_PATH), read_only=True) as con:
        con.execute(f"""
            copy (
                select user_id as visitor, 'App: ' || event_type as event, epoch_ms(ts) as time,
                       if(variant = 'control', 'old', 'new') as "group", session_id as session,
                       event_id as id, revenue, device_type as device, country, load_time_ms,
                       is_error, is_bot, received_at
                from raw.events join raw.assignments using (user_id)
                union all by name
                select user_id as visitor, 'App: purchase' as event, epoch_ms(timestamp '2026-05-25') as time,
                       'h-' || user_id as session, 'h-' || user_id as id, pre_exp_revenue as revenue
                from raw.user_covariates where pre_exp_revenue > 0
            ) to '{path}' (header)""")
        definition = con.execute("select * exclude (start_date, end_date) from raw.experiments").df()
        end = con.execute("select end_date from raw.experiments").fetchone()[0]
    expected = _results()

    copy = tmp_path / "copy.duckdb"
    with duckdb.connect(str(copy)) as con:
        con.execute((ROOT / "warehouse" / "schema.sql").read_text())
        con.execute("insert into raw.experiments by name from definition")
    monkeypatch.setattr(db, "DUCKDB_PATH", copy)
    names = {f"App: {e}": e for e in ("pageview", "click", "add_to_cart", "purchase")}
    report = event_import.load(DEMO_EXPERIMENT_ID, path, options=ImportOptions(
        events=names, groups={"old": "control"}, last_day=end.date()))
    assert report.ready and report.first_day == date(2026, 6, 1)
    with db.write_conn() as con:        # the last event can be later than midnight
        con.execute("update raw.experiments set end_date = ?", [end])
    run_dbt_build(copy, work_dir=tmp_path)
    assert _results() == expected


# --- The API and the command --------------------------------------------------
@pytest.fixture
def post(ask):
    from api.main import app

    def post(text=SHOP, name="events.csv", experiment_id="exp", **form):
        return TestClient(app).post(f"/experiments/{experiment_id}/import", data=form,
                                    files={"events": (name, text)})
    return post


def test_the_api_checks_first(ask, post, tmp_path):
    before = _everything(ask)
    r = post()
    assert r.status_code == 200 and r.json()["ready"] and r.json()["saved"] is None
    assert r.json()["first_event"] == "2026-06-01T23:50:00" and r.json()["first_day"] == "2026-06-01"
    r = post(options=json.dumps({"columns": {"user_id": "nope"}}))
    assert r.status_code == 422 and r.json()["detail"].startswith("'events.csv' has no column 'nope'")
    assert post(options='{"column": {}}').json()["detail"][0]["loc"] == ["column"]
    assert post(experiment_id="nope").status_code == 404
    assert post(text="", name="../../../evil.csv").json()["detail"].startswith("'evil.csv' is empty")
    assert post(name="..").json()["detail"] == "'file' is not a CSV, Parquet or JSON file"
    assert _everything(ask) == before


def test_the_api_imports_and_the_results_can_be_read(ask, post):
    """60 users a group with two page views each. In the treatment, half of them click once,
    in the control a quarter."""
    rows = [f"u{i},{event},2026-06-0{1 + i % 5} 10:00:00,{'AB'[i % 2]}" for i in range(120)
            for event in ["view", "view"] + ["click"] * (i % 4 == 1 or i % 8 == 0)]
    r = post("user,event,time,group\n" + "\n".join(rows), dry_run=False)
    assert r.status_code == 200, r.text
    assert r.json()["saved"] == {"n_events": 285, "n_known_events": 0, "n_users": 120}
    from api.main import app
    client = TestClient(app)
    results = client.get("/results/exp").json()
    assert (results["n_control"], results["n_treatment"]) == (60, 60)
    ctr = next(m for m in results["metrics"] if m["name"] == "ctr")
    assert (ctr["baseline"], ctr["treated"]) == (0.125, 0.25)
    assert client.get("/experiments/exp").json()["assigned_users"] == 120
    assert client.get("/assign/exp/u7").json()["because"] == {"imported": True}
    assert "no arrival times are known" in client.get("/health/late/exp").json()["detail"]
    again = post(dry_run=False)
    assert again.status_code == 422 and "already has data of 120 users" in again.json()["detail"]


@pytest.mark.parametrize("error, status", [(DataExistsError("x"), 409), (DbtBuildError("x"), 500)])
def test_errors_while_importing_have_a_status(post, monkeypatch, error, status):
    def fail(*_, **__):
        raise error

    monkeypatch.setattr(event_import, "import_data", fail)
    assert post(dry_run=False).status_code == status


def _run(*args):
    return CliRunner().invoke(cli.app, ["import-data", *map(str, args)], env={"COLUMNS": "200"})


def test_the_command_shows_what_it_found(ask, file, monkeypatch):
    built = []
    monkeypatch.setattr(event_import, "run_dbt_build", built.append)
    path = file(SHOP.replace("order_completed", "[bold]done"))
    before = _everything(ask)
    r = _run("exp", path, "--dry-run")
    assert r.exit_code == 0 and "Ready." in r.output and _everything(ask) == before
    for text in ("[bold]done", "not known", "1 users in control and 1 in treatment", "no session ids"):
        assert text in r.output, r.output
    r = _run("exp", path, "--event", "[bold]done=purchase")
    assert r.exit_code == 0 and "Imported 5 events and 2 users." in r.output and len(built) == 1
    r = _run("exp", path)
    assert r.exit_code == 1 and "✗ The experiment already has data of 2 users." in r.output
    assert "Nothing was imported." in r.output
    r = _run("exp", path, "--add")
    assert r.exit_code == 0 and "4 events were there already" in r.output


def test_the_command_passes_every_option_on(ask, file, monkeypatch):
    got = []

    def check(*args):
        got.append(args)
        raise ImportProblem("enough")

    monkeypatch.setattr(event_import, "check", check)
    events, groups = file(SHOP), file("", "groups.csv")
    r = _run("exp", events, "--dry-run", "--assignments", groups, "--column", "visitor=user_id", "--column",
             "=event_id", "--assignment-column", "id=user_id", "--event", "a=b=purchase", "--event", "scroll=",
             "--group", "A=treatment", "--first-day", "2026-06-01", "--last-day", "2026-06-03", "--day-first",
             "--skip-bad-rows", "--replace")
    assert r.exit_code == 1 and r.output == "enough\n"
    assert got == [("exp", events, groups, ImportOptions(
        columns={"user_id": "visitor", "event_id": ""}, assignment_columns={"user_id": "id"},
        events={"a=b": "purchase", "scroll": ""}, groups={"A": "treatment"}, first_day="2026-06-01",
        last_day="2026-06-03", date_order="day_first", skip_bad_rows=True, existing="replace"))]
    _run("exp", events, "--dry-run", "--month-first", "--add")
    assert got[1][3] == ImportOptions(date_order="month_first", existing="add")
    for wrong in (("--event", "scroll"), ("--event", "scroll=swipe"), ("--column", "visitor=usr")):
        r = _run("exp", events, "--dry-run", *wrong)
        assert r.exit_code == 2 and "Invalid value" in r.output and len(got) == 2
