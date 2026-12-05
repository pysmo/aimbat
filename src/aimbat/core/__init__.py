# flake8: noqa: E402, F403
"""Building blocks of `aimbat.actions` and the AIMBAT interfaces.

The functions in this module give finer control than `aimbat.actions`. They
allow several operations to share one transaction, and changes to be
inspected before they are saved.

Every function takes a session and operates on the records in
`aimbat.models`. Changes remain in the session until it is committed, and a
rollback discards them.

The functions cover the following areas:

- **Data**: adding data to the project (`add_data_to_project`), with each
  data source linked to its sensor, event and seismogram records.
- **Events, seismograms, stations and sensors**: retrieving and deleting
  records.
- **Phases**: adding and deleting phases (`add_phase`, `delete_phase`),
  selecting them (`resolve_phase`), and reading or setting the parameters of
  a phase and of its members.
- **Alignment**: ICCS (`run_iccs`) and MCCC (`run_mccc`) runs on a phase,
  and the setting of picks, time windows and the CC threshold.
- **Snapshots**: creating, restoring and deleting snapshots of a phase
  (`create_snapshot`, `rollback_to_snapshot`).
- **Quality values**: checking whether stored quality values still match the
  current parameters (`Validity`).
- **Projects**: creating and deleting a project (`create_project`,
  `delete_project`), and upgrading a project created by an earlier version
  of AIMBAT (`upgrade_project`).
"""

from .._utils import export_module_names

_internal_names = set(dir())

from ._data import *
from ._event import *
from ._iccs import *
from ._migrations import *
from ._note import *
from ._phase import *
from ._pick import *
from ._project import *
from ._prune import *
from ._seismogram import *
from ._sensor import *
from ._snapshot import *
from ._station import *
from ._validity import *

__all__ = [s for s in dir() if not s.startswith("_") and s not in _internal_names]

export_module_names(globals(), __name__)

del _internal_names
