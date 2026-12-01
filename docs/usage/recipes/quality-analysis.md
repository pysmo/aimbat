### Quality analysis

Once alignment has run across many events, quality metrics accumulate on the
members of each phase (`AimbatSeismogramParameters.quality`) and on each phase
(`phase.quality`): `iccs_cc` (correlation with the ICCS stack, available as
soon as the phase has been opened), and, once MCCC has run, `mccc_cc_mean`
(mean pairwise correlation, a proxy for signal-to-noise), `mccc_error` (formal
timing standard error, `pd.Timedelta`), and the phase-level `mccc_rmse` (global
array fit, `pd.Timedelta`). The dump functions below return them as rows for
a pandas DataFrame, which supports aggregation and plotting with pandas and
matplotlib. See [Quality Assessment](../quality.md) for how to interpret these
values.

A stored value stays in the database after a parameter or initial pick it was
computed from changes, but it no longer applies. The dump functions return
only the values that still apply, and leave the others empty.

#### Build a per-member DataFrame across all phases

[`dump_seismogram_parameter_table`][aimbat.core.dump_seismogram_parameter_table]
returns one row per member of a phase, labelled with the event time, phase name
and component. Without a phase or an event, it covers every phase:

```python
import pandas as pd
from sqlmodel import Session

from aimbat.core import dump_seismogram_parameter_table
from aimbat.db import engine

with Session(engine) as session:
    rows = dump_seismogram_parameter_table(session, from_read_model=True)

df = pd.DataFrame(rows)
```

Times are ISO strings and time differences are seconds, as in the JSON dumps of
the CLI. The `name` column holds the network and station name. From here, the
frame supports grouping by station, phase or event, pivoting on event,
filtering by a quality threshold, or plotting directly with matplotlib.

#### Station-level quality summary

Grouping the frame by station and phase aggregates the metrics across every
event recorded at a station:

```python
summary = df.groupby(["name", "phase_name"])[
    ["iccs_cc", "mccc_cc_mean", "mccc_error"]
].agg(["mean", "sem", "count"])
```

#### Phase-level quality summary

[`dump_phase_quality_table`][aimbat.core.dump_phase_quality_table] aggregates
the valid metrics of the members of each phase and also carries the global
`mccc_rmse` array-fit value:

```python
from aimbat.core import dump_phase_quality_table

with Session(engine) as session:
    phases = pd.DataFrame(dump_phase_quality_table(session))

labels = df[["phase_id", "event_time", "phase_name", "component"]].drop_duplicates()
phases = phases.merge(labels, on="phase_id")
```

Each row holds `cc_mean`, `mccc_cc_mean` and `mccc_error` with their standard
errors (`cc_mean_sem`, ...), and `mccc_rmse`, the global array fit of the
phase, useful for comparing event difficulty across a dataset.
