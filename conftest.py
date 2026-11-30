"""Clear the developer's AIMBAT environment before any test module imports it.

`aimbat.settings` reads `AIMBAT_*` variables on import, and the CLI and the
shell read `DEFAULT_*` variables, also in the subprocesses the tests start.
This file is loaded before `tests/conftest.py`, which imports `aimbat`.

`aimbat.settings` also reads a `.env` file in the working directory, which
cannot be cleared like a variable. The run stops if that file sets an AIMBAT
setting.
"""

import os
from pathlib import Path

import pytest

for _name in list(os.environ):
    if _name.startswith("AIMBAT_") or _name in {
        "DEFAULT_EVENT_ID",
        "DEFAULT_PHASE",
        "DEFAULT_COMPONENT",
    }:
        del os.environ[_name]


def _dotenv_sets_aimbat_settings(path: Path) -> bool:
    """Return whether the dotenv file at `path` sets an `AIMBAT_` setting."""
    if not path.is_file():
        return False
    for line in path.read_text(encoding="utf-8").splitlines():
        key = line.strip().removeprefix("export ").lstrip()
        if key.lower().startswith("aimbat_"):
            return True
    return False


def pytest_configure(config: pytest.Config) -> None:
    """Stop the run if `./.env` sets an AIMBAT setting."""
    dotenv = Path(".env")
    if _dotenv_sets_aimbat_settings(dotenv):
        raise pytest.UsageError(
            f"{dotenv.resolve()} sets AIMBAT settings, which the tests would use "
            + "in place of the defaults. Move it aside to run the tests."
        )
