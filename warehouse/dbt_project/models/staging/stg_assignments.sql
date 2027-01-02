-- Deduplicate assignments and enforce one variant per (experiment, user).
-- If a user somehow appears twice (double-assignment bug), keep the FIRST
-- assignment only -- switching a user mid-experiment invalidates their data.
-- The singular test assert_no_double_assignment.sql guards this invariant.

with source as (
    select * from {{ source('raw', 'assignments') }}
),

deduped as (
    select
        *,
        row_number() over (
            partition by experiment_id, user_id
            order by assigned_at, loaded_at
        ) as _rn
    from source
    where variant in ('control', 'treatment')
)

select
    assignment_id,
    experiment_id,
    user_id,
    variant,
    assigned_at,
    eligibility,
    loaded_at
from deduped
where _rn = 1
