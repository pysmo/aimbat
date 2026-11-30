"""Clear the developer's AIMBAT environment before any test module imports it.

`aimbat.settings` reads `AIMBAT_*` variables on import, and the CLI and the
shell read `DEFAULT_*` variables, also in the subprocesses the tests start.
This file is loaded before `tests/conftest.py`, which imports `aimbat`.
"""

import os

for _name in list(os.environ):
    if _name.startswith("AIMBAT_") or _name in {
        "DEFAULT_EVENT_ID",
        "DEFAULT_PHASE",
        "DEFAULT_COMPONENT",
    }:
        del os.environ[_name]
