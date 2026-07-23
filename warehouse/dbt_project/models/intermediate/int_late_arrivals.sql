-- Late-arrival diagnostic: events that landed in the warehouse more than 24h
-- after they occurred. A high late-arrival rate means the metrics computed at
-- any given moment may be incomplete (a data-pipeline validity problem).

select
    a.experiment_id,
    a.variant,
    count(*)                                                  as total_events,
    count(*) filter (where e.arrival_lag_hours > 24)          as late_events,
    {{ safe_divide("count(*) filter (where e.arrival_lag_hours > 24)", "count(*)") }}
        as late_arrival_rate
from {{ ref('stg_events') }} e
join {{ ref('stg_assignments') }} a
    on e.user_id = a.user_id
group by a.experiment_id, a.variant
