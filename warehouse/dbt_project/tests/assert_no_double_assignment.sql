-- A user must have exactly one variant within an experiment. Any (experiment,
-- user) pair with more than one distinct variant is a double-assignment bug that
-- contaminates the experiment. This test returns offending rows (0 = pass).

select
    experiment_id,
    user_id,
    count(distinct variant) as n_variants
from {{ ref('stg_assignments') }}
group by experiment_id, user_id
having count(distinct variant) > 1
