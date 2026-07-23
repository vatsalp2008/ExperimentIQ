-- Event-level base for all experiment analysis: every assigned user's events
-- that occurred AFTER their assignment and before the experiment ended.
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
  and e.event_ts <= x.end_date
