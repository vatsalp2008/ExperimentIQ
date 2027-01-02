-- Late-arrival diagnostic: events that landed in the warehouse more than 24h
-- after they occurred, per day and group. A day's metrics are incomplete until its
-- last event has arrived, so a readout straight after the end comes too early. If one
-- group's events arrive later than the other's, early readouts are also biased.
-- Imported events often don't say when they arrived. Those are not counted.
--
-- The API reads it on every visit, so it is stored as a table.

{{ config(materialized='table') }}

select
    experiment_id,
    variant,
    cast(event_ts as date)                           as event_date,
    count(*)                                         as total_events,
    count(*) filter (where arrival_lag_hours > 24)   as late_events,
    {{ safe_divide("count(*) filter (where arrival_lag_hours > 24)", "count(*)") }}
        as late_arrival_rate,
    max(arrival_lag_hours)                           as slowest_hours
from {{ ref('int_experiment_users') }}
where arrival_lag_hours is not null
group by experiment_id, variant, cast(event_ts as date)
