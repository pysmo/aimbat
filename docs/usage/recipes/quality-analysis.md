### Quality analysis

Once alignment has run across many events, quality metrics accumulate on the
members of each phase (`AimbatSeismogramParameters.quality`) and on each phase
(`phase.quality`): `iccs_cc` (correlation with the ICCS stack, available as
soon as the phase has been opened), and, once MCCC has run, `mccc_cc_mean`
(mean pairwise correlation, a proxy for signal-to-noise), `mccc_error` (formal
timing standard error, `pd.Timedelta`), and the phase-level `mccc_rmse` (global
array fit, `pd.Timedelta`). Querying the members directly and building a
DataFrame from them supports aggregation and plotting with pandas and
matplotlib. See [Quality Assessment](../quality.md) for how to interpret these
values.

A stored value stays in the database after a parameter or initial pick it was
computed from changes, but it no longer applies.
[`Validity`][aimbat.core.Validity] tells which values still match the current
parameters. It is built once per session, after any changes, and used to skip
the values that do not.

#### Build a per-member DataFrame across all phases

The most flexible starting point is a flat DataFrame with one row per member of
a phase:

```python
from sqlalchemy.orm import selectinload
from sqlmodel import Session, select
import pandas as pd

from aimbat.core import Validity
from aimbat.db import engine
from aimbat.models import AimbatPhase, AimbatSeismogram, AimbatSeismogramParameters
from aimbat.utils import rel

with Session(engine) as session:
    validity = Validity.read(session)
    members = session.exec(
        select(AimbatSeismogramParameters).options(
            selectinload(rel(AimbatSeismogramParameters.phase)).selectinload(
                rel(AimbatPhase.event)
            ),
            selectinload(rel(AimbatSeismogramParameters.seismogram)).selectinload(
                rel(AimbatSeismogram.station)
            ),
            selectinload(rel(AimbatSeismogramParameters.quality)),
        )
    ).all()

    rows = []
    for member in members:
        q = member.quality
        iccs_ok = q is not None and validity.iccs_cc(member.phase_id, member.seismogram_id)
        mccc_ok = q is not None and validity.mccc(member.phase_id)
        station = member.seismogram.station
        rows.append({
            "station": f"{station.network}.{station.name}",
            "event_time": member.phase.event.time,
            "phase": member.phase.name,
            "component": member.phase.component,
            "iccs_cc": q.iccs_cc if iccs_ok else None,
            "mccc_cc_mean": q.mccc_cc_mean if mccc_ok else None,
            "mccc_error_s": q.mccc_error.total_seconds() if (mccc_ok and q.mccc_error) else None,
        })

df = pd.DataFrame(rows)
```

From here, the frame supports grouping by station, phase or event, pivoting on
event, filtering by a quality threshold, or plotting directly with matplotlib.

#### Station-level quality summary

Grouping the frame by station and phase aggregates the metrics across every
event recorded at a station:

```python
summary = df.groupby(["station", "phase"])[["iccs_cc", "mccc_cc_mean", "mccc_error_s"]].agg(
    ["mean", "sem", "count"]
)
```

#### Phase-level quality summary

[`SeismogramQualityStats.from_phase`][aimbat.models.SeismogramQualityStats.from_phase]
aggregates the valid metrics of the members of a phase and also carries the
global `mccc_rmse` array-fit value:

```python
from aimbat.models import SeismogramQualityStats

with Session(engine) as session:
    validity = Validity.read(session)
    phases = session.exec(
        select(AimbatPhase).options(
            selectinload(rel(AimbatPhase.seismogram_parameters)).selectinload(
                rel(AimbatSeismogramParameters.quality)
            ),
            selectinload(rel(AimbatPhase.quality)),
        )
    ).all()
    stats = [SeismogramQualityStats.from_phase(p, validity) for p in phases]
```

Each `stats` item exposes `cc_mean`, `mccc_cc_mean` and `mccc_error` with their
standard errors (`cc_mean_sem`, ...), and `mccc_rmse`, the global array fit of
that phase, useful for comparing event difficulty across a dataset.
