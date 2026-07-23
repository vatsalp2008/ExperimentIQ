-- CORE MODEL. One row per user per experiment. Everything statistical runs on
-- top of this. SQL-native metric computation -- no Python needed to get here.

with post_assignment_events as (
    select
        user_id,
        experiment_id,
        variant,
        session_id,
        event_type,
        revenue
    from {{ ref('int_experiment_users') }}
),

user_metrics as (
    select
        user_id,
        experiment_id,
        variant,
        count(distinct session_id)                                       as sessions,
        count(*) filter (where event_type = 'purchase')                  as purchases,
        coalesce(sum(revenue) filter (where event_type = 'purchase'), 0) as revenue,
        max(case when event_type = 'purchase' then 1 else 0 end)         as converted,
        count(*) filter (where event_type = 'click')                     as clicks,
        count(*) filter (where event_type = 'pageview')                  as pageviews
    from post_assignment_events
    group by user_id, experiment_id, variant
)

select
    um.*,
    -- Ratio metrics computed safely (NULL when denominator is 0).
    {{ safe_divide('um.clicks', 'um.pageviews') }}   as ctr,
    {{ safe_divide('um.purchases', 'um.sessions') }} as purchase_rate,
    -- Pre-experiment covariate for CUPED (0 when the user has no history).
    coalesce(uc.pre_exp_revenue, 0)                  as pre_exp_revenue
from user_metrics um
left join {{ ref('stg_user_covariates') }} uc using (user_id)
