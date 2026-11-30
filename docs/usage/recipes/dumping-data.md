### Dumping data

Every major entity, and several of its sub-resources, has a `dump` subcommand
that prints its table as JSON, for archiving or scripting:

```bash
aimbat event dump
aimbat event dump --alias   # camelCase field names
```

`data`, `event`, `station`, `seismogram`, `pick`, `phase` and `snapshot` each
have one, plus `parameter dump` and `quality dump` variants where those
sub-resources exist (`aimbat phase parameter dump`, `aimbat phase quality dump`,
`aimbat seismogram parameter dump`, `aimbat snapshot quality dump`).

The equivalent core function follows `dump_<entity>_table`, e.g.
[`dump_event_table`][aimbat.core.dump_event_table]:

```python
from sqlmodel import Session
from aimbat.db import engine
from aimbat.core import dump_event_table

with Session(engine) as session:
    events = dump_event_table(session, by_alias=True)
```

`snapshot dump` is the one exception: it combines five related tables into a
single JSON object, cross-referenced by `snapshot_id`, rather than dumping
one table:

```python
from aimbat.core import (
    dump_phase_parameter_snapshot_table,
    dump_phase_quality_snapshot_table,
    dump_seismogram_parameter_snapshot_table,
    dump_seismogram_quality_snapshot_table,
    dump_snapshot_table,
)

with Session(engine) as session:
    data = {
        "snapshots": dump_snapshot_table(session),
        "phase_parameters": dump_phase_parameter_snapshot_table(session),
        "seismogram_parameters": dump_seismogram_parameter_snapshot_table(session),
        "phase_quality": dump_phase_quality_snapshot_table(session),
        "seismogram_quality": dump_seismogram_quality_snapshot_table(session),
    }
```

| Key | Contents | Always present |
| --- | --- | --- |
| `snapshots` | metadata (ID, phase, sequence, time, comment, `automatic` flag) | Yes |
| `phase_parameters` | phase parameter snapshots | Yes |
| `seismogram_parameters` | per-member parameter snapshots | Yes |
| `phase_quality` | phase quality (MCCC RMSE) | Only if quality metrics exist |
| `seismogram_quality` | per-member quality (ICCS CC, MCCC metrics) | Only if quality metrics exist |

`aimbat snapshot dump` (CLI) and `snapshot dump` (shell) build the same object.
