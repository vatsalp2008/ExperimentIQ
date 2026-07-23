-- Sample Ratio Mismatch diagnostic (counts + expected split). The chi-square
-- test itself is run in the Python stats engine (srm.py); this mart supplies the
-- observed counts and the configured expectation so the check is reproducible.

with counts as (
    select
        m.experiment_id,
        count(*) filter (where m.variant = 'control')   as control_n,
        count(*) filter (where m.variant = 'treatment') as treatment_n,
        count(*)                                         as total_n
    from {{ ref('experiment_metrics') }} m
    group by m.experiment_id
)

select
    c.experiment_id,
    c.control_n,
    c.treatment_n,
    c.total_n,
    e.traffic_split                                     as expected_treatment_split,
    {{ safe_divide('c.treatment_n', 'c.total_n') }}     as observed_treatment_split
from counts c
join {{ ref('stg_experiments') }} e using (experiment_id)
