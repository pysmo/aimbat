"""Functional tests for the AIMBAT sampledata CLI commands.

All commands are invoked in-process via ``app()`` with
``aimbat.settings.sampledata_dir`` monkeypatched to a temporary directory.
The behaviour of the download and delete functions is tested offline in
``tests/unit/utils/test_sampledata.py``.
"""

import shutil
from collections.abc import Callable
from pathlib import Path
from urllib.error import URLError

import pytest

import aimbat._config as _config
import aimbat.utils

_MAX_ATTEMPTS = 3


@pytest.fixture()
def sampledata_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Path:
    """Patches ``aimbat.settings.sampledata_dir`` to a temporary directory.

    Args:
        tmp_path: The pytest tmp_path fixture.
        monkeypatch: The pytest monkeypatch fixture.

    Returns:
        Path to the temporary sample data directory.
    """
    target = tmp_path / "sample-data"
    monkeypatch.setattr(_config.settings, "sampledata_dir", target)
    return target


@pytest.mark.slow
def test_download_fetches_seismograms(
    sampledata_dir: Path, cli: Callable[[str], None]
) -> None:
    """The real archive is downloaded and contains BHZ seismogram files."""
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        try:
            cli("utils sampledata download")
            break
        except (URLError, TimeoutError, ConnectionError):
            if attempt == _MAX_ATTEMPTS:
                raise
            shutil.rmtree(sampledata_dir, ignore_errors=True)

    assert list(sampledata_dir.rglob("*BHZ"))


@pytest.mark.parametrize(("args", "force"), [("", False), (" --force --yes", True)])
def test_download_passes_force(
    cli: Callable[[str], None],
    monkeypatch: pytest.MonkeyPatch,
    args: str,
    force: bool,
) -> None:
    calls: list[bool] = []
    monkeypatch.setattr(aimbat.utils, "download_sampledata", calls.append)

    cli(f"utils sampledata download{args}")

    assert calls == [force]


def test_delete_removes_directory(
    sampledata_dir: Path, cli: Callable[[str], None]
) -> None:
    sampledata_dir.mkdir()
    (sampledata_dir / "file.sac").write_bytes(b"")

    cli("utils sampledata delete --yes")

    assert not sampledata_dir.exists()
