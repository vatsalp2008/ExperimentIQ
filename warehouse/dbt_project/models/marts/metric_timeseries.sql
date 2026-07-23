-- Daily metric values per variant, used to draw the novelty-effect curve
-- (treatment lift by day) and assignment-balance-over-time diagnostics.
--
-- Metrics are computed per active user per day, then averaged within the
-- variant so the daily series is comparable to the pooled experiment metrics.

with daily_user as (
    select
        experiment_id,
        variant,
        user_id,
        cast(event_ts as date)                            as event_date,
        count(*) filter (where event_type = 'purchase')   as purchases,
        coalesce(sum(revenue) filter (where event_type = 'purchase'), 0) as revenue,
        max(case when event_type = 'purchase' then 1 else 0 end) as converted,
        count(*) filter (where event_type = 'click')      as clicks,
        count(*) filter (where event_type = 'pageview')   as pageviews
    from {{ ref('int_experiment_users') }}
    group by experiment_id, variant, user_id, cast(event_ts as date)
)

select
    experiment_id,
    variant,
    event_date,
    count(*)                                          as active_users,
    avg(revenue)                                      as mean_revenue,
    avg(converted)                                    as conversion_rate,
    {{ safe_divide('sum(clicks)', 'sum(pageviews)') }} as ctr
from daily_user
group by experiment_id, variant, event_date
