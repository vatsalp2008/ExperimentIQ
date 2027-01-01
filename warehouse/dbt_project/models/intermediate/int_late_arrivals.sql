-- Late-arrival diagnostic: events that landed in the warehouse more than 24h
-- after they occurred. A high late-arrival rate means the metrics computed at
-- any given moment may be incomplete (a data-pipeline validity problem).

select
    experiment_id,
    variant,
    count(*)                                         as total_events,
    count(*) filter (where arrival_lag_hours > 24)   as late_events,
    {{ safe_divide("count(*) filter (where arrival_lag_hours > 24)", "count(*)") }}
        as late_arrival_rate
from {{ ref('int_experiment_users') }}
group by experiment_id, variant
