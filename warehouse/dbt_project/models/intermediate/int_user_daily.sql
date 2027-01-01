-- One row per user per experiment per day: each user's activity on that day.
--
-- The daily building block. metric_timeseries averages it per variant, and the
-- sequential-testing readout adds it up to see what each user's totals were at the
-- end of every day. The API reads it on every visit, so it is stored as a table.

{{ config(materialized='table') }}

select
    experiment_id,
    variant,
    user_id,
    cast(event_ts as date)                                           as event_date,
    count(distinct session_id)                                       as sessions,
    count(*) filter (where event_type = 'pageview')                  as pageviews,
    count(*) filter (where event_type = 'click')                     as clicks,
    count(*) filter (where event_type = 'purchase')                  as purchases,
    coalesce(sum(revenue) filter (where event_type = 'purchase'), 0) as revenue
from {{ ref('int_experiment_users') }}
group by experiment_id, variant, user_id, cast(event_ts as date)
