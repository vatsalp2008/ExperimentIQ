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
    event_date,
    sum(known_arrivals)::bigint                                  as total_events,
    sum(late_arrivals)::bigint                                   as late_events,
    {{ safe_divide('sum(late_arrivals)', 'sum(known_arrivals)') }} as late_arrival_rate,
    max(slowest_hours)                                           as slowest_hours
from {{ ref('int_user_daily') }}
where known_arrivals > 0
group by experiment_id, variant, event_date
