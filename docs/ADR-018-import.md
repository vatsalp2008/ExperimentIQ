# ADR-018: Imported events are checked first, then it is all or nothing

**Status:** Accepted

## Context
The platform could only analyze events from its own simulator. To be of use for a real
experiment, it has to take events from somewhere else, and every company has its own names
for columns, events and groups, its own way of writing a time, and some broken rows.

A readout looks equally convincing when half of the purchases are missing because nobody
noticed that they are called `checkout_done`. So the question is less how to read a file
than how to avoid a wrong result from a file that was misunderstood.

## Decision
- **A file is checked before anything is written.** The report lists which columns, events
  and groups were recognized, which rows have problems, how many users would count, and
  what will be missing. The dashboard checks again after every choice.
- **Recognize what is common, ask for the rest.** A name that isn't known is never guessed
  from the values. Questions without a safe default have to be answered: which group is
  the control, whether 6/1 is in June or in January, whether to add to existing data.
- **Rows with problems stop the import** until somebody says to leave them out.
- **It is one transaction.** An error leaves the warehouse as it was.
- **Events without an id get one that follows from the event:** user, name, time, and a
  number if the same event occurs again. Importing the file a second time gives the same
  ids, and nothing is added.
- **Without session ids, a visit ends after 30 minutes without an event, and at midnight.**
  The dbt model `int_sessions` has used the same rule from the start.
- **The covariate for CUPED comes from the events.** The model `int_pre_experiment` adds up
  what each user spent in the 14 days before the experiment.
- **All values are read as text first,** and whoever knows what a column means says how to
  read it. DuckDB can guess types and the layout of a CSV file, but one broken row was
  enough to make it read whole lines as one column.

## Rationale
- **A question costs a moment, a wrong guess costs the result.** Swapped groups turn a loss
  into a win, and nothing in the readout would show it.
- **Leaving out rows silently can bias the comparison.** If the new version writes revenue
  as "20 EUR" and the old one as 20, exactly the purchases of one group disappear.
- **Ids have to survive a second export.** People export the last 30 days every week, and
  the files overlap. Only the events that are new should count.
- **SQL over whole columns is fast enough** to check again after every click: 1.2 million
  rows take 3 seconds.

## Consequences
- **Somebody in both groups is a problem,** because it isn't clear what they saw. Leaving
  them out takes all their events with them.
- **Groups may be known from the events only.** Then people take part from their first
  event with a group, or from the first day of the experiment if that is later.
- **Results are per active user.** Somebody with a group but without any event doesn't
  count. The report says how many there are.
- **An event counts for every experiment its user is in.** That is how the warehouse works,
  also for simulated events. The report names the other experiments.
- **Ids that start over in every file are refused** if they are in the warehouse with
  another user or time. Otherwise new events would be taken for known ones.
- **The API refuses requests from other websites.** A browser sends a file to any address
  without asking first, and this one can replace an experiment's data.
- **Four kinds of events** are all there is: page view, click, add to cart and purchase.
  Everything else can be left out or counted as one of them.
