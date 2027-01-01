-- Daily value of every metric, per variant. Used for the novelty check (does the
-- treatment effect fade?), the live replay and assignment balance over time.
--
-- Each column is named after its metric in stats_engine/metrics.py, and is
-- computed the same way over one day's active users: a mean over users, or a
-- total over a total.

select
    experiment_id,
    variant,
    event_date,
    count(*)                                                  as active_users,
    {{ safe_divide('sum(purchases)', 'sum(sessions)') }}      as purchase_rate,
    avg(case when purchases > 0 then 1 else 0 end)            as conversion_rate,
    avg(revenue)                                              as revenue,
    {{ safe_divide('sum(clicks)', 'sum(pageviews)') }}        as ctr,
    {{ safe_divide('sum(pageviews)', 'sum(sessions)') }}      as pageviews_per_session
from {{ ref('int_user_daily') }}
group by experiment_id, variant, event_date
