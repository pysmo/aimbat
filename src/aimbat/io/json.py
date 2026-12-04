"""JSON data source support for AIMBAT.

Provides sensor, station and event creation from JSON files:

- `JSON_STATION` (`DataType.JSON_STATION`): a JSON file containing a single
  sensor, with its station nested as in pysmo's protocols. The sensor's
  `latitude` and `longitude` are optional and given together, and its
  `elevation` is optional. Where omitted, they are taken from the station.
  Its `depth` is optional, and `null` where omitted. A sensor given without
  them is at the station:

    ```json
    {
        "location_code": "00",
        "station": {
            "network_code": "IU",
            "station_code": "ANMO",
            "latitude": 34.9459,
            "longitude": -106.4572,
            "elevation": 1820.0
        }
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
  initial picks. Each names its seismogram by the codes of its channel and
  the origin time of its event. The codes are normalised as pysmo's
  identities normalise them, so an empty, blank or `"--"` location code all
  name a sensor without one:

    ```json
    [
        {
            "network_code": "IU",
            "station_code": "ANMO",
            "location_code": "00",
            "channel_code": "BHZ",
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
from typing import TYPE_CHECKING, Annotated, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    StringConstraints,
    TypeAdapter,
    field_validator,
    model_validator,
)

from pysmo.lib.identities import ChannelIdentity

from aimbat.logger import logger
from aimbat.types import PydanticChannelCode, PydanticPhaseName, PydanticTimestamp

from ._base import (
    PickRecord,
    SeismogramReadContext,
    SourcePick,
    event_creator,
    file_source_present,
    pick_records_reader,
    sensor_creator,
    source_probe,
)
from ._data import DataType

if TYPE_CHECKING:
    from aimbat.models import AimbatEvent, AimbatSensor

__all__ = [
    "create_event_from_json",
    "create_sensor_from_json",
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


type _Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
"""A network or station code: not empty once surrounding whitespace is removed."""


class _StationEntry(BaseModel):
    """The station of a `JSON_STATION` file."""

    model_config = ConfigDict(extra="forbid")

    network_code: _Code
    station_code: _Code
    latitude: float
    longitude: float
    elevation: float | None = None


class _SensorEntry(BaseModel):
    """The content of a `JSON_STATION` file."""

    model_config = ConfigDict(extra="forbid")

    location_code: str = ""
    latitude: float | None = None
    longitude: float | None = None
    elevation: float | None = None
    depth: float | None = None
    station: _StationEntry

    @model_validator(mode="after")
    def _location_given_whole(self) -> Self:
        """Refuse a sensor latitude without its longitude, or the other way round."""
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError(
                "A sensor's latitude and longitude are given together or not at all."
            )
        return self


@sensor_creator(DataType.JSON_STATION)
def create_sensor_from_json(path: str | PathLike[str]) -> AimbatSensor:
    """Create an `AimbatSensor`, with its station, from a JSON file.

    Args:
        path: Path to the JSON file.

    Returns:
        A new `AimbatSensor` instance.

    Raises:
        ValueError: If the file is not valid JSON.
        ValidationError: If the file does not describe a sensor.
    """
    from pysmo import MiniSensor, MiniStation
    from pysmo.lib.identities import SensorIdentity, StationIdentity

    from aimbat.models import AimbatSensor

    logger.debug(f"Reading sensor data from {path}.")

    entry = _SensorEntry.model_validate(_load_json(path))
    station = MiniStation(
        identity=StationIdentity(
            network_code=entry.station.network_code,
            station_code=entry.station.station_code,
        ),
        latitude=entry.station.latitude,
        longitude=entry.station.longitude,
        elevation=entry.station.elevation,
    )
    return AimbatSensor.from_sensor(
        MiniSensor(
            identity=SensorIdentity(
                station=station.identity, location_code=entry.location_code
            ),
            station=station,
            latitude=(
                entry.latitude if entry.latitude is not None else station.latitude
            ),
            longitude=(
                entry.longitude if entry.longitude is not None else station.longitude
            ),
            elevation=(
                entry.elevation if entry.elevation is not None else station.elevation
            ),
            depth=entry.depth,
        )
    )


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

    network_code: _Code
    station_code: _Code
    location_code: str
    channel_code: PydanticChannelCode
    event_time: PydanticTimestamp
    phase: PydanticPhaseName
    time: PydanticTimestamp

    @field_validator("channel_code", mode="before")
    @classmethod
    def _strip_channel_code(cls, value: object) -> object:
        """Remove surrounding whitespace before the length check."""
        return value.strip() if isinstance(value, str) else value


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
            channel=ChannelIdentity.from_codes(
                entry.network_code,
                entry.station_code,
                entry.location_code,
                entry.channel_code,
            ),
            event_time=entry.event_time,
            pick=SourcePick(entry.phase, entry.time, f"entry {index}"),
        )
        for index, entry in enumerate(
            _pick_entries.validate_python(_load_json(sourcename))
        )
    )
