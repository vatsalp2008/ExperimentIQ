-- Event-level base for all experiment analysis: every assigned user's events
-- that occurred AFTER their assignment and before the experiment ended. An
-- experiment without an end date is still running and keeps every later event.
--
-- Filtering to post-assignment events is a causal-validity requirement: an event
-- that happened before a user was bucketed cannot have been caused by the
-- treatment. The singular test assert_events_after_assignment.sql enforces it.

select
    e.event_id,
    e.user_id,
    e.session_id,
    e.event_type,
    e.revenue,
    e.event_ts,
    e.device_type,
    e.country,
    e.arrival_lag_hours,
    a.experiment_id,
    a.variant,
    a.assigned_at,
    x.end_date
from {{ ref('stg_events') }} e
join {{ ref('stg_assignments') }} a
    on e.user_id = a.user_id
join {{ ref('stg_experiments') }} x
    on a.experiment_id = x.experiment_id
where e.event_ts >= a.assigned_at
  -- Not "end_date is null or ...": DuckDB 1.5.5 fails on that with an internal error.
  and e.event_ts <= coalesce(x.end_date, 'infinity'::timestamp)
