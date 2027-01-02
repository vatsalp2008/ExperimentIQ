-- CORE MODEL. One row per user per experiment. Everything statistical runs on
-- top of this. SQL-native metric computation -- no Python needed to get here.

with user_metrics as (
    select
        user_id,
        experiment_id,
        variant,
        sum(sessions)::bigint                            as sessions,
        sum(session_seconds)                             as session_seconds,
        sum(pageviews)::bigint                           as pageviews,
        sum(checked_pageviews)::bigint                   as checked_pageviews,
        sum(page_errors)::bigint                         as page_errors,
        {{ merged_lists('load_times') }}                 as load_times,
        sum(clicks)::bigint                              as clicks,
        sum(purchases)::bigint                           as purchases,
        sum(revenue)                                     as revenue,
        max(case when purchases > 0 then 1 else 0 end)   as converted
    from {{ ref('int_user_daily') }}
    group by user_id, experiment_id, variant
)

select
    um.*,
    -- Ratio metrics computed safely (NULL when denominator is 0).
    {{ safe_divide('um.clicks', 'um.pageviews') }}   as ctr,
    {{ safe_divide('um.purchases', 'um.sessions') }} as purchase_rate,
    -- Pre-experiment covariate for CUPED (0 when the user has no history).
    coalesce(uc.pre_exp_revenue, pre.revenue, 0)     as pre_exp_revenue
from user_metrics um
left join {{ ref('stg_user_covariates') }} uc using (user_id)
left join {{ ref('int_pre_experiment') }} pre using (experiment_id, user_id)
