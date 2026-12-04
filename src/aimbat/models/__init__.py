# flake8: noqa: E402, F403
"""ORM classes mapping to AIMBAT database tables.

Each class in this module corresponds to a table in the SQLite project database
and is built on [SQLModel](https://sqlmodel.tiangolo.com), which combines
SQLAlchemy (for database access) with Pydantic (for validation).

Observations, brought in by import:

- `AimbatEvent`: a seismic event.
- `AimbatStation`: a station, identified by its network and station codes.
- `AimbatSensor`: a sensor of a station, identified by its location code,
  with its own location, elevation and depth.
- `AimbatSeismogram`: one recording of one event by one sensor on one
  channel, with its timing metadata (`begin_time`, `delta`). Waveform data are accessed via the
  associated `AimbatDataSource`.
- `AimbatDataSource`: the logical source of a seismogram's waveform and its
  type (e.g. SAC).
- `AimbatPick`: the initial pick of one phase on one seismogram.

Processing decisions and state:

- `AimbatPhase`: one phase of one event on one component, the unit of
  processing. Its members are the seismograms of its event on its component.
- `AimbatPhaseParameters`: processing parameters shared by the members of a
  phase (window bounds, bandpass filter, MCCC settings, etc.).
- `AimbatSeismogramParameters`: the processing state of one member (`flip`,
  `select`, `refined_pick`).
- `AimbatPhaseQuality` and `AimbatSeismogramQuality`: live quality metrics,
  each stored with the fingerprint of the parameters it was computed from.
- `AimbatSnapshot`: a point-in-time copy of a phase's processing state, held
  in `AimbatPhaseParametersSnapshot`, `AimbatPhaseQualitySnapshot`,
  `AimbatSeismogramParametersSnapshot` and `AimbatSeismogramQualitySnapshot`.
"""

from .._utils import export_module_names

_internal_names = set(dir())

from ._models import *
from ._parameters import *
from ._quality import *
from ._readers import *

__all__ = [s for s in dir() if not s.startswith("_") and s not in _internal_names]

export_module_names(globals(), __name__)

del _internal_names
