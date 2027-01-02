-- Experiment config, lightly typed.

select
    experiment_id,
    name,
    hypothesis,
    primary_metric,
    guardrail_metrics,
    traffic_split,
    start_date,
    end_date,
    status,
    targeting
from {{ source('raw', 'experiments') }}
