-- Clean event stream: filter bots, drop malformed rows, deduplicate on event_id.
-- Bots are 2% of simulated traffic; excluding them here means every downstream
-- model is bot-free by construction (a staging responsibility, not a mart one).

with source as (
    select * from {{ source('raw', 'events') }}
),

deduped as (
    select
        *,
        row_number() over (
            partition by event_id
            order by received_at
        ) as _rn
    from source
    where is_bot = false
      and event_type in ('pageview', 'click', 'add_to_cart', 'purchase')
)

select
    event_id,
    user_id,
    session_id,
    event_type,
    page,
    -- Revenue only meaningful for purchases; null everything else defensively.
    case when event_type = 'purchase' then revenue end as revenue,
    ts                                                  as event_ts,
    device_type,
    country,
    received_at,
    -- Only pages load.
    case when event_type = 'pageview' then load_time_ms end as load_time_ms,
    case when event_type = 'pageview' then is_error end     as is_error,
    -- Hours between the event happening and landing in the warehouse.
    date_diff('second', ts, received_at) / 3600.0       as arrival_lag_hours
from deduped
where _rn = 1
