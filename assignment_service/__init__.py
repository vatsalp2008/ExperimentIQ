"""Which group of an experiment is a user in?

    hasher.py        picks the group: a pure function of user, experiment and split
    log.py           remembers it in Postgres, so that it never changes again
    settings.py      the experiment's status and split, cached in Redis
    main.py          the HTTP service (`make assignments`)
    sync.py          copies the log into the warehouse for the analysis
    eligibility.py   targeting rules; no experiment uses them yet
"""
