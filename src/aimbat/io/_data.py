"""Data types recognised by AIMBAT's I/O dispatch layer.

Defines the `DataType` enum used to route station, event, and seismogram
creation and reading/writing to the data source registered for a given type,
along with `DATATYPE_SUFFIXES`, which maps each type to its file suffixes.
`DATATYPE_SUFFIXES` applies only to file-based sources (all current types);
non-file sources of a given type are not described by it.
"""

from enum import StrEnum, auto

__all__ = [
    "DATATYPE_SUFFIXES",
    "DataType",
]


class DataType(StrEnum):
    """Valid AIMBAT data types."""

    SAC = auto()
    """SAC (Seismic Analysis Code) waveform file. Provides station, event, and seismogram data."""

    JSON_EVENT = auto()
    """JSON file containing a single seismic event record."""

    JSON_STATION = auto()
    """JSON file containing a single seismic station record."""

    MSEED = auto()
    """miniSEED waveform file. Waveform data only - no station or event data."""

    JSON_PICKS = auto()
    """JSON file containing initial picks for seismograms already in a project."""


DATATYPE_SUFFIXES: dict[DataType, list[str]] = {
    DataType.SAC: [".sac", ".bhz", ".bhn", ".bhe"],
    DataType.JSON_EVENT: [".json"],
    DataType.JSON_STATION: [".json"],
    DataType.MSEED: [".mseed", ".miniseed", ".ms"],
    DataType.JSON_PICKS: [".json"],
}
"""`.json` maps to `JSON_EVENT`, `JSON_STATION` and `JSON_PICKS`, so a suffix alone
never resolves to one `DataType` - callers must pass an explicit `DataType`
for JSON sources rather than inferring it from this mapping."""
