-- Per-user conversion funnel per experiment, respecting the first occurrence of
-- each step (SQL-optimization showcase, Challenge 3).

with ordered_events as (
    select
        user_id,
        experiment_id,
        variant,
        event_type,
        event_ts,
        row_number() over (
            partition by user_id, experiment_id, event_type
            order by event_ts
        ) as event_rank
    from {{ ref('int_experiment_users') }}
),

funnel_steps as (
    select
        user_id,
        experiment_id,
        variant,
        max(case when event_type = 'pageview'    then 1 else 0 end) as reached_pageview,
        max(case when event_type = 'click'       then 1 else 0 end) as reached_click,
        max(case when event_type = 'add_to_cart' then 1 else 0 end) as reached_cart,
        max(case when event_type = 'purchase'    then 1 else 0 end) as reached_purchase
    from ordered_events
    where event_rank = 1   -- first occurrence of each step only
    group by user_id, experiment_id, variant
)

select * from funnel_steps
