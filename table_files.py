"""Reads a table from a CSV, Parquet or JSON file, with every value as text, and turns
that text into numbers and times.

DuckDB can guess how a file is laid out and what its values are, but not reliably: one
row with a missing comma, and it takes whole lines for a single column. An id that looks
like a UUID comes back in lower case. So the layout of a CSV file follows from its header
line, and whoever knows what a column means says how to read its values.
"""
from __future__ import annotations

import csv
import glob
import gzip
import io
import re
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import duckdb

_READERS = {
    ".csv": "csv", ".tsv": "csv", ".txt": "csv", ".parquet": "parquet",
    ".json": "json", ".jsonl": "json", ".ndjson": "json",
}
FILE_TYPES = [*_READERS, ".gz"]


_DATE = r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})"         # as people write it: 6/1/2026
_CLOCKS = ["", " %H:%M", " %H:%M:%S", " %I:%M %p", " %I:%M:%S %p"]

# How text becomes a value, for the SQL that reads a table. What can't be read becomes NULL.
VALUE_MACROS = rf"""
-- Many programs write a word where there is nothing, such as R with its NA.
create macro or_null(text) as
    case when lower(trim(text)) not in ('', 'na', 'n/a', 'nan', 'null', 'none', '\n') then trim(text) end;

create macro read_number(text) as
    case when isfinite(try_cast(text as double)) then try_cast(text as double) end;

-- 20260601140322, or the time since 1970 in seconds, or in thousandths and so on of them.
create macro read_digits(text, digits) as case length(digits)
    when 8 then try_strptime(digits, '%Y%m%d')
    when 12 then try_strptime(digits, '%Y%m%d%H%M')
    when 14 then try_strptime(digits, '%Y%m%d%H%M%S')
    when 10 then make_timestamp((text::decimal(38, 6) * 1000000)::bigint)
    when 13 then make_timestamp(digits::bigint * 1000)
    when 16 then make_timestamp(digits::bigint)
    when 19 then make_timestamp(digits::bigint // 1000)
end;

-- The first, second or third number of a date such as 6/1/2026.
create macro written_date(text, part) as
    try_cast(regexp_extract(text, '{_DATE}', part) as integer);

create macro read_any_time(text, formats) as case
    when regexp_full_match(text, '\d+(\.\d+)?') then read_digits(text, split_part(text, '.', 1))
    when regexp_matches(text, '{_DATE}')
        then try_strptime(regexp_replace(text, '{_DATE}', '\1/\2/\3'), formats)
    else try_cast(text as timestamptz) at time zone 'UTC'       -- ISO 8601
end;

create macro read_time(text, formats) as
    case when read_any_time(text, formats) between '2000-01-01' and '2100-01-01'
         then read_any_time(text, formats) end;
"""


class UnreadableFile(ValueError):
    """The message says what is wrong with the file."""


@dataclass(frozen=True)
class TableFile:
    path: Path
    source: str                 # SQL for the table itself
    columns: dict[str, str]     # every column's name, and SQL for its value as text

    def copy_to(self, con: duckdb.DuckDBPyConnection, table: str, values: dict[str, str]) -> None:
        """Create ``table`` with these columns, and ``row``: 1 for the first row, and so on."""
        columns = ", ".join(f"{sql} as {name}" for name, sql in values.items())
        try:
            con.execute(f"create table {table} as "
                        f"select row_number() over () as row, {columns} from {self.source}")
        except duckdb.Error as e:
            raise UnreadableFile(f"'{self.path.name}' can't be read: {_first_line(e)}") from e

    def broken_lines(self, con: duckdb.DuckDBPyConnection) -> tuple[int, int, str] | None:
        """Lines of a CSV file that were left out because they are broken: how many, the
        first one's number, and what is wrong with it. Ask after reading the table."""
        if not self.source.startswith("read_csv"):
            return None
        count, line, error = con.execute(
            "select count(distinct line), min(line), arg_min(error_message, line) "
            "from reject_errors join reject_scans using (scan_id, file_id) where file_path = ?",
            [str(self.path)],
        ).fetchall()[0]
        return (count, line, error.splitlines()[0].rstrip(".")) if count else None


def open_table(con: duckdb.DuckDBPyConnection, path: Path) -> TableFile:
    """Values inside objects get columns of their own, such as ``properties.revenue``."""
    suffixes = [s.lower() for s in path.suffixes]
    if suffixes[-1:] == [".gz"]:
        suffixes.pop()
    kind = _READERS.get(suffixes[-1] if suffixes else "")
    if kind is None:
        raise UnreadableFile(f"'{path.name}' is not a CSV, Parquet or JSON file")
    try:
        return {"csv": _csv, "parquet": _parquet, "json": _json}[kind](con, path)
    except (duckdb.Error, OSError, EOFError, zlib.error) as e:      # the last three: a broken .gz
        raise UnreadableFile(f"'{path.name}' can't be read: {_first_line(e)}") from e


def date_order(con: duckdb.DuckDBPyConnection, table: str, column: str) -> str | None:
    """Does a date like 6/1/2026 start with the day? In most files some day is after the
    12th, which settles it. If not, the answer is one of these dates."""
    example, first, second = con.execute(
        f"select min({column}), max(written_date({column}, 1)), max(written_date({column}, 2)) "
        f"from {table} where written_date({column}, 1) is not null").fetchall()[0]
    if example is None:
        return None
    return "day_first" if first > 12 else "month_first" if second > 12 else example


def date_formats(order: str | None) -> list[str]:
    """For ``read_time``."""
    date = "%d/%m" if order == "day_first" else "%m/%d"
    return [f"{date}/{year}{clock}" for year in ("%y", "%Y") for clock in _CLOCKS]


def _csv(con: duckdb.DuckDBPyConnection, path: Path) -> TableFile:
    with (gzip.open if path.suffix.lower() == ".gz" else open)(path, "rb") as file:
        start = file.read(100_000)
    if b"\0" in start:
        raise UnreadableFile(f"'{path.name}' is not a text file in UTF-8")
    text = start.decode("utf-8-sig", errors="replace")
    first_line = re.sub('"[^"]*"', "", text.partition("\n")[0])      # without quoted names
    separator = max(",;\t|", key=first_line.count)
    header = next(csv.reader(io.StringIO(text), delimiter=separator), None)
    if not header:
        raise UnreadableFile(f"'{path.name}' is empty, or starts with an empty line")

    columns = {}
    for i, name in enumerate(header):
        name = name.strip() or f"column {i + 1}"
        columns[name if name not in columns else f"{name} ({i + 1})"] = f"c{i}"
    layout = ", ".join(f"c{i}: 'VARCHAR'" for i in range(len(header)))
    return TableFile(
        path,
        f"read_csv({_path(path)}, auto_detect = false, header = true, delim = {_text(separator)}, "
        f"quote = '\"', escape = '\"', columns = {{{layout}}}, store_rejects = true)",
        columns,
    )


def _parquet(con: duckdb.DuckDBPyConnection, path: Path) -> TableFile:
    source = f"read_parquet({_path(path)})"
    return TableFile(path, source, {
        name: f"cast({sql} as varchar)" for name, sql in _flat(_types(con, source))
    })


def _json(con: duckdb.DuckDBPyConnection, path: Path) -> TableFile:
    guess = (f"read_json({_path(path)}, sample_size = -1, maximum_depth = -1, "
             "map_inference_threshold = -1)")
    types = _types(con, guess)
    layout = ", ".join(f"{_name(name)}: {_text(_all_text(t))}" for name, t in types)
    return TableFile(path, f"read_json({_path(path)}, columns = {{{layout}}})", dict(_flat(types)))


def _types(con: duckdb.DuckDBPyConnection, source: str) -> list[tuple]:
    return [(name, type_) for name, type_, *_ in con.execute(f"from {source} limit 0").description]


def _flat(types: list[tuple], name_before: str = "", sql_before: str = "") -> Iterator[tuple[str, str]]:
    for name, type_ in types:
        if type_.id == "struct":
            yield from _flat(type_.children, f"{name_before}{name}.", f"{sql_before}{_name(name)}.")
        else:
            yield name_before + name, sql_before + _name(name)


def _all_text(type_) -> str:
    """The same type with text in place of every number, date and so on."""
    if type_.id != "struct":
        return "VARCHAR"
    return f"STRUCT({', '.join(f'{_name(n)} {_all_text(t)}' for n, t in type_.children)})"


def _name(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _text(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _path(path: Path) -> str:
    """DuckDB reads every file that matches, so a name like ``events[1].csv`` has to be
    protected."""
    return _text(glob.escape(str(path)))


def _first_line(error: Exception) -> str:
    return str(error).splitlines()[0]
