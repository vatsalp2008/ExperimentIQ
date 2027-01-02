"""Which group of an experiment is a user in?

    hasher.py        picks the group: a pure function of user, experiment and split
    log.py           remembers it in Postgres, so that it never changes again
    settings.py      the experiment's status, split and rules, cached in Redis
    main.py          the HTTP service (`make assignments`)
    sync.py          copies the log into the warehouse for the analysis
    eligibility.py   the experiment's targeting rules: who can take part?
"""
