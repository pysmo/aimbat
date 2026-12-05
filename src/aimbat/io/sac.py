"""SAC file I/O for AIMBAT.

Reads and writes seismogram data from SAC files via `pysmo`, and creates
`AimbatSensor` (with its `AimbatStation`), `AimbatEvent`, and
`AimbatSeismogram` model instances from SAC file metadata. A SAC file has one
location, which pysmo gives to both the station and the sensor.

The picks of a SAC file are its `a` and `t0` to `t9` headers. A pick is
named by the label in its `k` header (`ka`, `kt0`, ...). An unlabelled `a`
is P, and an unlabelled `t` header has no name.

This module registers its capabilities with the I/O dispatch layer on import,
so importing it is sufficient to enable SAC support.
"""

from __future__ import annotations

from os import PathLike
from typing import TYPE_CHECKING

import numpy as np
import numpy.typing as npt

from pysmo.classes import SAC

from aimbat.logger import logger

from ._base import (
    SeismogramReadContext,
    SourcePick,
    SourceRecords,
    SourceRecordsRequest,
    event_creator,
    file_source_present,
    seismogram_creator,
    seismogram_data_reader,
    seismogram_data_writer,
    sensor_creator,
    source_probe,
    source_records_reader,
)
from ._data import DataType

if TYPE_CHECKING:
    from aimbat.models import AimbatEvent, AimbatSeismogram, AimbatSensor

__all__ = [
    "create_event_from_sacfile",
    "create_seismogram_from_sacfile",
    "create_sensor_from_sacfile",
    "read_records_from_sacfile",
    "read_seismogram_data_from_sacfile",
    "sac_source_present",
    "write_seismogram_data_to_sacfile",
]


@source_probe(DataType.SAC)
def sac_source_present(context: SeismogramReadContext) -> bool:
    """Return whether the SAC file backing this seismogram still exists.

    Args:
        context: Read context whose `sourcename` names the SAC file.

    Raises:
        SourceUnavailableError: If presence cannot be determined right now
            (an unreadable file, a missing parent directory, an unreachable
            mount).
    """
    return file_source_present(context.sourcename)


@seismogram_data_reader(DataType.SAC)
def read_seismogram_data_from_sacfile(
    context: SeismogramReadContext,
) -> npt.NDArray[np.floating]:
    """Read seismogram waveform data from a SAC file.

    Args:
        context: Read context whose `sourcename` names the SAC file.

    Returns:
        Seismogram amplitude data.
    """

    logger.debug(f"Reading seismogram data from {context.sourcename}.")

    return SAC.from_file(context.sourcename).seismogram.data


@seismogram_data_writer(DataType.SAC)
def write_seismogram_data_to_sacfile(
    sacfile: str | PathLike[str], data: npt.NDArray[np.floating]
) -> None:
    """Write seismogram waveform data to a SAC file.

    Args:
        sacfile: Name of the SAC file.
        data: Seismogram amplitude data to write.
    """

    logger.debug(f"Writing seismogram data to {sacfile}.")

    sac = SAC.from_file(sacfile)
    sac.seismogram.data = data
    sac.write(sacfile)


def _sensor_from_sac(sac: SAC) -> AimbatSensor:
    """Build an `AimbatSensor`, with its station, from an already-read SAC file."""

    from aimbat.models import AimbatSensor

    return AimbatSensor.from_sensor(sac.sensor)


def _event_from_sac(sac: SAC) -> AimbatEvent:
    """Build an `AimbatEvent` from an already-read SAC file."""

    from aimbat.models import AimbatEvent

    return AimbatEvent.model_validate(sac.event)


def _seismogram_from_sac(sac: SAC) -> AimbatSeismogram:
    """Build an `AimbatSeismogram`, with its channel code, from an already-read SAC file.

    The channel code is read from `kcmpnm` alone, so a file without station
    headers still gives one.
    """

    from aimbat.models import AimbatSeismogram

    return AimbatSeismogram.model_validate(
        {
            "begin_time": sac.seismogram.begin_time,
            "delta": sac.seismogram.delta,
            "channel_code": (sac.native.kcmpnm or "").strip(),
        }
    )


_PICK_HEADERS = ("a", *(f"t{i}" for i in range(10)))


def _picks_from_sac(sac: SAC) -> tuple[SourcePick, ...]:
    """Return the picks of an already-read SAC file."""
    picks = []
    for header in _PICK_HEADERS:
        time = getattr(sac.timestamps, header)
        if time is None:
            continue
        label = (getattr(sac.native, f"k{header}") or "").strip()
        name = label or ("P" if header == "a" else None)
        picks.append(SourcePick(phase_name=name, time=time, field=header))
    return tuple(picks)


@source_records_reader(DataType.SAC)
def read_records_from_sacfile(request: SourceRecordsRequest) -> SourceRecords:
    """Build every record a request asks for from one read of a SAC file.

    Args:
        request: The records wanted, and the SAC file to build them from.

    Returns:
        The requested records.
    """

    logger.debug(f"Reading records from {request.sourcename}.")

    sac = SAC.from_file(request.sourcename)
    return SourceRecords(
        sensor=_sensor_from_sac(sac) if request.sensor else None,
        event=_event_from_sac(sac) if request.event else None,
        seismogram=_seismogram_from_sac(sac) if request.seismogram else None,
        picks=_picks_from_sac(sac) if request.picks else (),
        end_time=sac.seismogram.end_time if request.picks else None,
    )


@sensor_creator(DataType.SAC)
def create_sensor_from_sacfile(sacfile: str | PathLike[str]) -> AimbatSensor:
    """Create an `AimbatSensor` instance, with its station, from a SAC file.

    Args:
        sacfile: Name of the SAC file.

    Returns:
        A new `AimbatSensor` instance.
    """

    logger.debug(f"Reading sensor data from {sacfile}.")

    return _sensor_from_sac(SAC.from_file(sacfile))


@event_creator(DataType.SAC)
def create_event_from_sacfile(sacfile: str | PathLike[str]) -> AimbatEvent:
    """Create an `AimbatEvent` instance from a SAC file.

    Args:
        sacfile: Name of the SAC file.

    Returns:
        A new `AimbatEvent` instance.
    """

    logger.debug(f"Reading event data from {sacfile}.")

    return _event_from_sac(SAC.from_file(sacfile))


@seismogram_creator(DataType.SAC)
def create_seismogram_from_sacfile(sacfile: str | PathLike[str]) -> AimbatSeismogram:
    """Create an `AimbatSeismogram` instance from a SAC file.

    Args:
        sacfile: Name of the SAC file.

    Returns:
        A new `AimbatSeismogram` instance.
    """

    logger.debug(f"Reading seismogram metadata from {sacfile}.")

    return _seismogram_from_sac(SAC.from_file(sacfile))
