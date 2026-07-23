-- Causal validity: no event used in experiment analysis may predate the user's
-- assignment. int_experiment_users is supposed to enforce this; this test proves
-- it. Any row returned is a leak of pre-assignment behaviour (0 = pass).

select
    event_id,
    user_id,
    experiment_id,
    event_ts,
    assigned_at
from {{ ref('int_experiment_users') }}
where event_ts < assigned_at
