-- Guardrail metrics per variant. Guardrails are metrics that must NOT regress
-- even if the primary metric wins (e.g. latency, error rate, page load). Here we
-- surface CTR and revenue-per-user as guardrails alongside a simulated page-load
-- proxy (pageviews per session -- a stand-in until real latency events exist).

with per_user as (
    select
        experiment_id,
        variant,
        ctr,
        revenue,
        {{ safe_divide('pageviews', 'sessions') }} as pageviews_per_session
    from {{ ref('experiment_metrics') }}
)

select
    experiment_id,
    variant,
    count(*)                     as n_users,
    avg(ctr)                     as mean_ctr,
    avg(revenue)                 as mean_revenue_per_user,
    avg(pageviews_per_session)   as mean_pageviews_per_session
from per_user
group by experiment_id, variant
