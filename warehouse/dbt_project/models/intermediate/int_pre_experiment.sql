-- What each user spent in the 14 days before the experiment: the covariate for CUPED.
-- Nobody had seen the change yet, so the change can't have caused it.
--
-- Only users with events from that time are in here, which takes imported data. Simulated
-- users bring their history along (raw.user_covariates).

with experiments as (
    select
        experiment_id,
        -- Without a start date, an experiment starts with its first user.
        coalesce(x.start_date, min(a.assigned_at)) as started_at
    from {{ ref('stg_experiments') }} x
    join {{ ref('stg_assignments') }} a using (experiment_id)
    group by experiment_id, x.start_date
)

select
    a.experiment_id,
    a.user_id,
    coalesce(sum(e.revenue), 0) as revenue
from {{ ref('stg_assignments') }} a
join experiments x using (experiment_id)
join {{ ref('stg_events') }} e
    on e.user_id = a.user_id
    and e.event_ts >= x.started_at - interval 14 day
    and e.event_ts < least(x.started_at, a.assigned_at)
group by a.experiment_id, a.user_id
