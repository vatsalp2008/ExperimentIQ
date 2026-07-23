-- Pre-experiment covariates (CUPED input), deduplicated on user_id.

with source as (
    select
        *,
        row_number() over (partition by user_id order by pre_exp_revenue desc) as _rn
    from {{ source('raw', 'user_covariates') }}
)

select
    user_id,
    pre_exp_revenue,
    pre_exp_sessions,
    pre_exp_purchases,
    account_age_days,
    country,
    device_type
from source
where _rn = 1
