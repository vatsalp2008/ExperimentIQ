-- One row per user per experiment per day: each user's activity on that day.
--
-- The daily building block. experiment_metrics adds it up per user, metric_timeseries
-- per variant, and the sequential-testing readout adds it up to see what each user's
-- totals were at the end of every day. The API reads it on every visit, so it is
-- stored as a table.
--
-- A visit that goes on past midnight counts as one visit on each day. That way the
-- days always add up to the whole.

{{ config(materialized='table') }}

with visits as (
    select
        experiment_id,
        variant,
        user_id,
        cast(event_ts as date)                                           as event_date,
        session_id,
        date_diff('millisecond', min(event_ts), max(event_ts)) / 1000.0  as seconds,
        count(*) filter (where event_type = 'pageview')                  as pageviews,
        -- Pages of which we know whether they failed, and those that did.
        count(is_error)                                                  as checked_pageviews,
        count(*) filter (where is_error)                                 as page_errors,
        list(load_time_ms) filter (where load_time_ms is not null)       as load_times,
        count(*) filter (where event_type = 'click')                     as clicks,
        count(*) filter (where event_type = 'purchase')                  as purchases,
        coalesce(sum(revenue), 0)                                        as revenue
    from {{ ref('int_experiment_users') }}
    group by experiment_id, variant, user_id, cast(event_ts as date), session_id
)

select
    experiment_id,
    variant,
    user_id,
    event_date,
    count(*)                                                         as sessions,
    sum(seconds)                                                     as session_seconds,
    sum(pageviews)::bigint                                           as pageviews,
    sum(checked_pageviews)::bigint                                   as checked_pageviews,
    sum(page_errors)::bigint                                         as page_errors,
    {{ merged_lists('load_times') }}                                 as load_times,
    sum(clicks)::bigint                                              as clicks,
    sum(purchases)::bigint                                           as purchases,
    sum(revenue)                                                     as revenue
from visits
group by experiment_id, variant, user_id, event_date
