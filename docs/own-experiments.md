# Your own experiments

Create one in the dashboard's **Builder** or with `POST /experiments`. You choose the
primary metric, the guardrails, the traffic split and the smallest change worth
finding. It can be limited to some users: countries, devices, or accounts up to a certain
age ("new users only" is 0 days). A new experiment has no data, so the next step is to
import or simulate some.

## Real events

The Builder's **Import data** card takes a file with events from your own app or shop:

<img src="images/import.png" width="540" alt="The Import data card after a file was chosen: how many events of how many users were found, which metrics will be missing, and what the file's own event and group names mean.">

The command line does the same:

```bash
.venv/bin/python cli.py import-data exp_checkout_v2 events.csv --dry-run      # only look
.venv/bin/python cli.py import-data exp_checkout_v2 events.csv \
    --column visitor=user_id --event checkout_done=purchase --group blue=control
```

The file can be CSV, Parquet or JSON, with one row per event: a user, the event's name and
the time. Everybody's group can be another column, a second file, or come from the
[assignment service](services.md#assignment-service). Revenue, sessions, devices, load times
and so on are used if they are there. Common names are recognized, and you say what the others
mean.

Nothing is written before the file has been checked. You see what was recognized, which
rows have problems, how many users each group has and which metrics will be missing. Then
it is everything or nothing, and importing a file twice adds nothing. If the events go back
to the 14 days before the experiment, CUPED uses what each user spent then
([ADR-018](ADR-018-import.md)).

Two checks with larger files:

- **The demo, exported under other names and imported again:** the same result for all nine
  metrics, for the traffic split and for every single day.
- **[Search logs published by Wikimedia](https://github.com/wikimedia-research/Discovery-Hiring-Analyst-2016)**
  (400,165 rows): group a clicks on 36.1% of its result pages and group b on 15.5%, as a
  separate query on the file confirms. The verdict is still *invalid*. The groups have
  29,427 and 38,586 users, which is not what a 50/50 split looks like. The description
  doesn't say which split was intended.

1.2 million events take about 9 seconds, including the dbt models.

## Simulated events

In the Builder or from the command line:

```bash
.venv/bin/python cli.py generate-data exp_checkout_v2 --scenario fading
```

A scenario decides what the change does to users, so the right verdict is known in
advance:

| Scenario | What happens to treated users | Right verdict |
|---|---|---|
| `winner` | Every metric improves and stays improved | ship |
| `no_effect` | Nothing changes | do not ship |
| `harmful` | Every metric gets worse | do not ship |
| `fading` | A strong first week that wears off, leaving a small gain | keep running |
| `guardrail_breach` | The primary metric improves while a guardrail gets worse | do not ship |

The default of 50,000 users over 21 days is enough to detect a 10% change in any
metric at a 50/50 split. To check that, every scenario was simulated four times with each
of the nine metrics as the primary one: **178 of 180 verdicts were right.** One winner was
told to keep running by a false novelty alarm, and one change without any effect looked
like a win. Tests at the 5% level make such mistakes now and then, by design.

Every experiment gets its own users, so generating data never changes the results of
another one. `make seed` and `make demo` start over with a new warehouse that holds
only the demo.
