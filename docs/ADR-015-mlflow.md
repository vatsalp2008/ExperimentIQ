# ADR-015: MLflow keeps the readouts that matter

**Status:** Accepted

## Context
Results are computed from the current tables whenever somebody asks, and nothing stored
the answer. Once more events arrive, or the data is generated again, nobody can tell
what an experiment showed on the day it was stopped. The registry keeps the history of
every definition ([ADR-012](ADR-012-experiment-registry.md)), but not of the results.

The spec names MLflow for this: "Track experiment variants, metrics, statistical
results".

## Decision
`tracking.py` records a readout at three moments: when the command line prints one, when
data was generated, and when an experiment is stopped. An experiment here is an
experiment in MLflow (`ExperimentIQ/<experiment_id>`), and each readout is a run:

| In MLflow | Holds |
|---|---|
| Run name | The verdict |
| Description | The reason and every check behind it |
| Parameters | The experiment's settings, with the version number from the registry |
| Metrics | Group sizes, the numbers behind the checks, and for every metric its estimate, interval, relative change and corrected p-value |
| Artifact `readout.json` | The full readout, the same as `GET /results/{id}` |

## Rationale
- **Moments, not page views.** The dashboard asks for results whenever a panel opens.
  Recording those as well would bury the readouts that led to a decision.
- **MLflow, not one more table in DuckDB.** The table would be quick to write, but
  comparing, charting and searching the readouts would all have to be built.
- **It never gets in the way.** The API answers first and records afterwards. If MLflow
  is not there, a short check finds out and nothing else happens. If it fails, the log
  gets a warning. A request gives up after 5 seconds, where MLflow would keep trying for
  minutes.
- **`mlflow-skinny` in Python, the server in Docker.** The full package would add more
  than 30 packages, among them Flask, SQLAlchemy and Matplotlib, to send the same runs.
- **Nothing leaves this computer.** MLflow reports its use to its makers unless told
  not to. Both the client and the server are told not to, and the server listens on this
  computer only.

## Consequences
- The history starts when MLflow does. Readouts from before, or from while it was off,
  are not added later.
- Printing the same readout twice gives two runs.
- **A list of readouts invites peeking.** Picking the day on which a p-value fell below
  0.05 is the mistake that [ADR-004](ADR-004-sequential-testing.md) is about. To compare
  readouts over time, use `checks/always_valid_p_value`.
- MLflow opens with its pages for language models. The runs are under *Model training*
  at the top left, and MLflow remembers that choice. Its background workers for
  evaluating such models are switched off: they took 1.5 of its 1.8 GB of memory.
- Deleting an experiment in MLflow lasts until its next readout, which brings it back
  with all its runs.
