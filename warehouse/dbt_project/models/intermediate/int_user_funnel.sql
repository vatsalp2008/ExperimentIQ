-- How far each user got: page view, click, cart, purchase. A step counts only if it came
-- after the one before, so a purchase from before the first click says nothing about clicks.

with users as (
    select
        experiment_id,
        user_id,
        variant,
        min(event_ts) filter (event_type = 'pageview') as viewed_at,
        list(event_ts) filter (event_type = 'click') as clicks,
        list(event_ts) filter (event_type = 'add_to_cart') as carts,
        max(event_ts) filter (event_type = 'purchase') as last_purchase_at
    from {{ ref('int_experiment_users') }}
    group by all
),

clicked as (
    select *, list_min(list_filter(clicks, lambda t: t >= viewed_at)) as clicked_at
    from users
),

carted as (
    select *, list_min(list_filter(carts, lambda t: t >= clicked_at)) as carted_at
    from clicked
)

select
    experiment_id,
    user_id,
    variant,
    (viewed_at is not null)::int as reached_pageview,
    (clicked_at is not null)::int as reached_click,
    (carted_at is not null)::int as reached_cart,
    coalesce(last_purchase_at >= carted_at, false)::int as reached_purchase
from carted
