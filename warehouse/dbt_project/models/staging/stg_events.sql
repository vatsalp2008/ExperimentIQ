-- Clean event stream: filter bots, drop malformed rows, deduplicate on event_id.
-- Bots are 2% of simulated traffic; excluding them here means every downstream
-- model is bot-free by construction (a staging responsibility, not a mart one).
--
-- Incremental: a build adds the events that were stored since the last one. An event
-- that arrives again later is already in here, so the first one to be stored counts.
-- When adding is not enough, dbt_build.py makes dbt start over (--full-refresh).

{{ config(
    materialized='incremental',
    incremental_strategy='append',
    on_schema_change='fail'
) }}

with source as (
    select * from {{ source('raw', 'events') }}
    where is_bot = false
      and event_type in ('pageview', 'click', 'add_to_cart', 'purchase')
    {% if is_incremental() %}
      and loaded_at > {{ built_until() }}
    {% endif %}
),

{% if is_incremental() %}
known as (
    select event_id from {{ this }} semi join source using (event_id)
),
{% endif %}

deduped as (
    select
        *,
        row_number() over (
            partition by event_id
            order by loaded_at, received_at
        ) as _rn
    from source
    {% if is_incremental() %}
    anti join known using (event_id)
    {% endif %}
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
    date_diff('second', ts, received_at) / 3600.0       as arrival_lag_hours,
    loaded_at
from deduped
where _rn = 1
