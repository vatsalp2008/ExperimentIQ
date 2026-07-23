-- Aggregate per variant: N, mean and stddev of the key metrics. Handy for a
-- quick glance and for sanity-checking the Python stats engine's inputs.

select
    experiment_id,
    variant,
    count(*)                    as n_users,
    avg(revenue)                as mean_revenue,
    stddev_samp(revenue)        as std_revenue,
    avg(converted)              as conversion_rate,
    avg(purchase_rate)          as mean_purchase_rate,
    avg(ctr)                    as mean_ctr,
    sum(purchases)              as total_purchases,
    sum(revenue)                as total_revenue
from {{ ref('experiment_metrics') }}
group by experiment_id, variant
