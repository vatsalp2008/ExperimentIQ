-- What each guardrail of an experiment shows, per variant: one row per experiment,
-- guardrail and variant. NULL if there is no data for it. Whether a difference is real
-- is for the stats engine to say.

with per_variant as (
    select
        experiment_id,
        variant,
        count(*) as n_users,
        {{ metric_values() }}
    from {{ ref('experiment_metrics') }}
    group by experiment_id, variant
),

all_metrics as (
    select *
    from per_variant unpivot include nulls (
        metric_value for metric in (columns(* exclude (experiment_id, variant, n_users)))
    )
),

guardrails as (
    select distinct experiment_id, unnest(guardrail_metrics) as metric
    from {{ ref('stg_experiments') }}
)

select
    experiment_id,
    metric,
    variant,
    n_users,
    metric_value
from all_metrics
join guardrails using (experiment_id, metric)
