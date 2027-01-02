"""The assignment log in Postgres: who is in which group, decided once.

The hash alone cannot promise that. It gives the same answer only as long as the
traffic split stays the same: lower it from 50% to 30%, and a fifth of all users move
from treatment to control in the middle of the experiment. So the first answer is
written down, and from then on the log decides.

Postgres because many requests write at once, which DuckDB does not allow. The primary
key makes a second group for the same user impossible, whatever the code does.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager

import psycopg
from psycopg.rows import class_row, scalar_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from assignment_service.hasher import assign_variant
from assignment_service.models import Assignment
from config import POSTGRES_URL

_TABLE = """
create table if not exists assignments (
    assignment_id uuid        not null default gen_random_uuid(),
    experiment_id text        not null,
    user_id       text        not null,
    variant       text        not null check (variant in ('control', 'treatment')),
    assigned_at   timestamptz not null default now(),
    primary key (experiment_id, user_id)
);
-- Before there were targeting rules, everybody could take part.
alter table assignments add column if not exists
    eligibility   jsonb       not null default '{"all_users": true}';
-- When Kafka was told about it (see publisher.py).
alter table assignments add column if not exists published_at timestamptz;
create index if not exists assignments_unpublished on assignments (assigned_at)
    where published_at is null
"""
_COLUMNS = "assignment_id::text, experiment_id, user_id, variant, assigned_at, eligibility"
_START_TIMEOUT_S = 5


class LogUnavailable(RuntimeError):
    def __init__(self) -> None:
        super().__init__("The assignment log is not reachable. Start Postgres with `make up`.")


class AssignmentLog:
    """Use it in a ``with`` block, which opens and closes its pool of connections."""

    def __init__(self, url: str = POSTGRES_URL) -> None:
        self._pool = ConnectionPool(
            url, min_size=1, max_size=10, timeout=2, open=False,
            kwargs={"autocommit": True, "connect_timeout": 2, "row_factory": class_row(Assignment)},
        )

    def __enter__(self) -> AssignmentLog:
        try:
            self._pool.open(wait=True, timeout=_START_TIMEOUT_S)
        except psycopg.OperationalError as e:
            raise LogUnavailable from e
        with self._connection() as con, con.transaction():
            # Workers that start together would otherwise all try to create the table.
            con.execute("select pg_advisory_xact_lock(hashtext('assignments'))")
            con.execute(_TABLE)
        return self

    def __exit__(self, *_) -> None:
        self._pool.close()

    @contextmanager
    def _connection(self) -> Iterator[psycopg.Connection[Assignment]]:
        try:
            with self._pool.connection() as con:
                yield con
        except psycopg.OperationalError as e:       # including "no free connection in time"
            raise LogUnavailable from e

    def find(self, experiment_id: str, user_id: str) -> Assignment | None:
        with self._connection() as con:
            return con.execute(
                f"select {_COLUMNS} from assignments where experiment_id = %s and user_id = %s",
                [experiment_id, user_id],
            ).fetchone()

    def assign(
        self, experiment_id: str, user_id: str, traffic_split: float, eligibility: dict
    ) -> tuple[Assignment, bool]:
        """Write down a new user, and why they can take part. Returns the user's
        assignment, and whether this call made it."""
        with self._connection() as con:
            made = con.execute(
                "insert into assignments (experiment_id, user_id, variant, eligibility) "
                f"values (%s, %s, %s, %s) on conflict do nothing returning {_COLUMNS}",
                [experiment_id, user_id, assign_variant(experiment_id, user_id, traffic_split),
                 Jsonb(eligibility)],
            ).fetchone()
        if made:
            return made, True
        return self.find(experiment_id, user_id), False     # another request was faster

    def all(self) -> list[Assignment]:
        with self._connection() as con:
            return con.execute(f"select {_COLUMNS} from assignments").fetchall()

    def publish(self, send: Callable[[list[Assignment]], None], limit: int) -> int:
        """Give ``send`` the oldest assignments that nobody has published yet, and write down
        that they are. If it raises an error, they are not. Returns how many there were."""
        with self._connection() as con, con.transaction():
            # If several workers do this at once, each one gets other rows.
            batch = con.execute(
                f"select {_COLUMNS} from assignments where published_at is null "
                "order by assigned_at limit %s for update skip locked", [limit],
            ).fetchall()
            if batch:
                send(batch)
                # Not before: a second request for one of these users would have to wait
                # until Kafka has answered.
                con.execute(
                    "update assignments set published_at = now() "
                    "from unnest(%s::text[], %s::text[]) as sent (e, u) "
                    "where experiment_id = e and user_id = u",
                    [[a.experiment_id for a in batch], [a.user_id for a in batch]],
                )
        return len(batch)

    def count_unpublished(self) -> int:
        with self._connection() as con, con.cursor(row_factory=scalar_row) as cursor:
            return cursor.execute(
                "select count(*) from assignments where published_at is null").fetchone()

    def is_up(self) -> bool:
        try:
            with self._connection() as con:
                con.execute("select 1")
            return True
        except LogUnavailable:
            return False
