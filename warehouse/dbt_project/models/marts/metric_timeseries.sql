-- Daily value of every metric, per variant. Used for the novelty check (does the
-- treatment effect fade?), the live replay and assignment balance over time.

select
    experiment_id,
    variant,
    event_date,
    count(*) as active_users,
    {{ metric_values() }}
from {{ ref('int_user_daily') }}
group by experiment_id, variant, event_date
