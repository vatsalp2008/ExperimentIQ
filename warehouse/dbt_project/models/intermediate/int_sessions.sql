-- Session reconstruction with the 30-minute inactivity rule, using window
-- functions only (SQL-optimization showcase, Challenge 2). A session also ends at
-- midnight, so that the sessions of all days add up.
--
-- We derive sessions independently from raw timestamps rather than trusting the
-- session_id column: this is how a warehouse rebuilds sessions when upstream
-- session stitching is unavailable or unreliable.

with event_gaps as (
    select
        user_id,
        event_ts,
        event_type,
        date_diff(
            'second',
            lag(event_ts) over (partition by user_id order by event_ts),
            event_ts
        ) / 60.0 as minutes_since_last_event,
        cast(event_ts as date)
            > lag(cast(event_ts as date)) over (partition by user_id order by event_ts)
            as is_new_day
    from {{ ref('stg_events') }}
),

session_starts as (
    select
        *,
        -- New session if the gap exceeds 30 minutes, at midnight, or if this is
        -- the user's first-ever event (NULL gap).
        case
            when minutes_since_last_event > 30
              or is_new_day
              or minutes_since_last_event is null
            then 1 else 0
        end as is_session_start
    from event_gaps
),

session_numbers as (
    select
        *,
        sum(is_session_start) over (
            partition by user_id
            order by event_ts
            rows unbounded preceding
        ) as session_number
    from session_starts
)

select
    user_id,
    md5(user_id || '-' || session_number::varchar) as session_id,
    session_number,
    min(event_ts)  as session_start,
    max(event_ts)  as session_end,
    count(*)       as event_count
from session_numbers
group by user_id, session_number
