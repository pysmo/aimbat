"""JSON data source support for AIMBAT.

Provides station and event creation from JSON files:

- `JSON_STATION` (`DataType.JSON_STATION`): a JSON file containing a single
  station record. Field names match `AimbatStation`:

    ```json
    {
        "name": "ANMO",
        "network": "IU",
        "location": "00",
        "channel": "BHZ",
        "latitude": 34.9459,
        "longitude": -106.4572,
        "elevation": 1820.0
    }
    ```

- `JSON_EVENT` (`DataType.JSON_EVENT`): a JSON file containing a single event
  record. Field names match `AimbatEvent`:

    ```json
    {
        "time": "2020-01-01T00:00:00Z",
        "latitude": 35.0,
        "longitude": -120.0,
        "depth": 10000.0
    }
    ```

- `JSON_PICKS` (`DataType.JSON_PICKS`): a JSON file containing a list of
  initial picks. Each names its seismogram by the codes of its station and
  the origin time of its event. The codes match only codes stored exactly as
  written:

    ```json
    [
        {
            "network": "IU",
            "station": "ANMO",
            "location": "00",
            "channel": "BHZ",
            "event_time": "2020-01-01T00:00:00Z",
            "phase": "P",
            "time": "2020-01-01T00:06:40.5Z"
        }
    ]
    ```
"""

from __future__ import annotations

import json
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, TypeAdapter

from aimbat.logger import logger
from aimbat.types import PydanticChannelCode, PydanticPhaseName, PydanticTimestamp

from ._base import (
    PickRecord,
    SeismogramReadContext,
    SourcePick,
    event_creator,
    file_source_present,
    pick_records_reader,
    source_probe,
    station_creator,
)
from ._data import DataType

if TYPE_CHECKING:
    from aimbat.models import AimbatEvent, AimbatStation

__all__ = [
    "create_event_from_json",
    "create_station_from_json",
    "json_source_present",
    "read_picks_from_json",
]


@source_probe(DataType.JSON_EVENT)
@source_probe(DataType.JSON_STATION)
def json_source_present(context: SeismogramReadContext) -> bool:
    """Return whether the JSON file backing this record still exists.

    Args:
        context: Read context whose `sourcename` names the JSON file.

    Raises:
        SourceUnavailableError: If presence cannot be determined right now
            (an unreadable file, a missing parent directory, an unreachable
            mount).
    """
    return file_source_present(context.sourcename)


def _load_json(path: str | PathLike[str]) -> object:
    """Read and parse a UTF-8 JSON file, naming the file on a parse error."""
    with Path(path).open(encoding="utf-8") as f:
        try:
            return json.load(f)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path} is not valid JSON: {exc}") from exc


@station_creator(DataType.JSON_STATION)
def create_station_from_json(path: str | PathLike[str]) -> AimbatStation:
    """Create an `AimbatStation` from a JSON file.

    Args:
        path: Path to the JSON file.

    Returns:
        A new `AimbatStation` instance.
    """
    from aimbat.models import AimbatStation

    logger.debug(f"Reading station data from {path}.")

    return AimbatStation.model_validate(_load_json(path))


@event_creator(DataType.JSON_EVENT)
def create_event_from_json(path: str | PathLike[str]) -> AimbatEvent:
    """Create an `AimbatEvent` from a JSON file.

    Args:
        path: Path to the JSON file.

    Returns:
        A new `AimbatEvent` instance.
    """
    from aimbat.models import AimbatEvent

    logger.debug(f"Reading event data from {path}.")

    return AimbatEvent.model_validate(_load_json(path))


class _PickEntry(BaseModel):
    """One entry of a `JSON_PICKS` file."""

    model_config = ConfigDict(extra="forbid")

    network: str
    station: str
    location: str
    channel: PydanticChannelCode
    event_time: PydanticTimestamp
    phase: PydanticPhaseName
    time: PydanticTimestamp


_pick_entries = TypeAdapter(list[_PickEntry])


@pick_records_reader(DataType.JSON_PICKS)
def read_picks_from_json(sourcename: str) -> tuple[PickRecord, ...]:
    """Read the initial picks of a `JSON_PICKS` file.

    Args:
        sourcename: Path to the JSON file.

    Raises:
        ValueError: If the file is not valid JSON.
        ValidationError: If the file is not a list of pick entries.
    """
    logger.debug(f"Reading picks from {sourcename}.")

    return tuple(
        PickRecord(
            network=entry.network,
            station=entry.station,
            location=entry.location,
            channel=entry.channel,
            event_time=entry.event_time,
            pick=SourcePick(entry.phase, entry.time, f"entry {index}"),
        )
        for index, entry in enumerate(
            _pick_entries.validate_python(_load_json(sourcename))
        )
    )
