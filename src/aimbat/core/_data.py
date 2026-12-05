"""Add data sources to an AIMBAT project.

Each data source supplies what its data type can: a sensor with its station,
an event, a seismogram and initial picks, or only initial picks for
seismograms already in the project. Stations, sensors, events and seismograms
already in the project are reused, and initial picks are written by
(seismogram, phase name), the later command winning. Nothing is deleted. A
data source that the models cannot represent is refused, and the whole call
with it.
"""

import math
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

import numpy as np
from pandas import Timedelta, Timestamp
from pydantic import TypeAdapter
from sqlalchemy.exc import NoResultFound
from sqlmodel import Session, col, select

from pysmo.tools.azdist import distance

from aimbat import settings
from aimbat.io import (
    DataType,
    PickRecord,
    SourcePick,
    read_pick_records,
    read_source_records,
    supports_event_creation,
    supports_pick_records_reading,
    supports_seismogram_creation,
    supports_sensor_creation,
)
from aimbat.logger import logger
from aimbat.models import (
    AimbatDataSource,
    AimbatEvent,
    AimbatPhase,
    AimbatPick,
    AimbatSeismogram,
    AimbatSensor,
    AimbatStation,
)
from aimbat.types import PydanticPhaseName
from aimbat.utils import check_field_name_flags, dump_models, exception_message
from aimbat.utils.formatters import fmt_timedelta

from ._phase import create_member_parameters, phase_name_warning

__all__ = [
    "AddDataReport",
    "AddedSource",
    "PickChange",
    "add_data_to_project",
    "dump_data_table",
    "get_data_for_event",
]

_FLOAT32_EPS = float(np.finfo(np.float32).eps)

_phase_names = TypeAdapter(list[PydanticPhaseName])


@dataclass(frozen=True)
class PickChange:
    """An initial pick that a call of `add_data_to_project` stores or moves."""

    seismogram_id: UUID
    channel: str
    """Label of the seismogram's channel, such as `IU.ANMO.00.BHZ`."""
    phase_name: str
    time: Timestamp
    previous: Timestamp | None
    """Time stored before the call, or `None` for a new pick."""
    sourcename: str
    """Data source the pick was read from."""


@dataclass(frozen=True)
class AddedSource:
    """A data source with a seismogram, and the records it is linked to."""

    sourcename: str
    seismogram_id: UUID
    sensor_id: UUID
    station_id: UUID
    event_id: UUID


@dataclass
class AddDataReport:
    """What a call of `add_data_to_project` did, or would do in a dry run."""

    sources: list[AddedSource] = field(default_factory=list)
    """Data sources with a seismogram, new or already in the project."""
    existing_station_ids: set[UUID] = field(default_factory=set)
    """Stations in the project before the call."""
    existing_sensor_ids: set[UUID] = field(default_factory=set)
    """Sensors in the project before the call."""
    existing_event_ids: set[UUID] = field(default_factory=set)
    """Events in the project before the call."""
    existing_seismogram_ids: set[UUID] = field(default_factory=set)
    """Seismograms in the project before the call."""
    pick_changes: list[PickChange] = field(default_factory=list)
    """Initial picks that are new or change time."""
    warnings: list[str] = field(default_factory=list)
    """Warnings about the phase names of `pick_changes`."""


@dataclass
class _Batch:
    """State shared by the data sources of one call."""

    phases: frozenset[str] | None
    new_seismograms: list[AimbatSeismogram] = field(default_factory=list)
    picks: dict[tuple[UUID, str], tuple[Timestamp, str]] = field(default_factory=dict)
    """Picks written so far, with the data source of each, by seismogram and
    phase name."""


def _same(a: float | None, b: float | None) -> bool:
    """Return whether two coordinates agree within float32 precision."""
    if a is None or b is None:
        return a is b
    return math.isclose(a, b, rel_tol=_FLOAT32_EPS, abs_tol=_FLOAT32_EPS)


def _stored_source(session: Session, filters: Sequence[Any]) -> Callable[[], str]:
    """Return a function that names a data source of a stored sensor or event, for messages."""

    def name() -> str:
        sourcename = session.exec(
            select(AimbatDataSource.sourcename)
            .join(AimbatSeismogram)
            .where(*filters)
            .limit(1)
        ).first()
        return sourcename if sourcename is not None else "an earlier import"

    return name


def _refuse_moved(
    what: str,
    fields: Sequence[str],
    new: AimbatEvent,
    stored: AimbatEvent,
    sourcename: str,
    stored_source: Callable[[], str],
) -> None:
    """Refuse an event whose coordinates differ from the stored record."""
    moved = _moved_fields(fields, new, stored)
    if moved:
        raise ValueError(
            f"{what} in {sourcename} differs from the one read from "
            + f"{stored_source()}: {moved}."
        )


def _link_station(
    session: Session, new_station: AimbatStation, sourcename: str
) -> AimbatStation | None:
    """Return the project's station with the identity of `new_station`, if any.

    A stored station keeps its location. A different location in a later
    data source is only logged.
    """
    stored = session.exec(
        select(AimbatStation)
        .where(AimbatStation.network_code == new_station.network_code)
        .where(AimbatStation.station_code == new_station.station_code)
    ).one_or_none()
    if stored is not None and not all(
        _same(getattr(new_station, name), getattr(stored, name))
        for name in ("latitude", "longitude", "elevation")
    ):
        logger.debug(
            f"Station {stored.identity} in {sourcename} is placed elsewhere than "
            + "the stored station. Keeping the stored location."
        )
    return stored


def _link_sensor(
    session: Session, new_sensor: AimbatSensor, sourcename: str
) -> AimbatSensor:
    """Return the project's sensor with the identity of `new_sensor`, or add it.

    Raises:
        ValueError: If the stored sensor is placed elsewhere (see
            `_check_sensor_moved`).
    """
    station = _link_station(session, new_sensor.station, sourcename)
    if station is None:
        logger.debug(f"Adding station {new_sensor.station.identity}.")
        session.add(new_sensor.station)
    else:
        stored = session.exec(
            select(AimbatSensor)
            .where(AimbatSensor.station_id == station.id)
            .where(AimbatSensor.location_code == new_sensor.location_code)
        ).one_or_none()
        if stored is not None:
            _check_sensor_moved(
                new_sensor,
                stored,
                sourcename,
                _stored_source(session, [AimbatSeismogram.sensor_id == stored.id]),
            )
            return stored
        new_sensor.station = station
    logger.debug(f"Adding sensor {new_sensor.identity}.")
    session.add(new_sensor)
    return new_sensor


def _sensor_values(sensor: AimbatSensor) -> dict[str, float | None]:
    """Return the location, elevation and depth of a sensor, a missing depth as 0."""
    return {
        "latitude": sensor.latitude,
        "longitude": sensor.longitude,
        "elevation": sensor.elevation,
        "depth": sensor.depth if sensor.depth is not None else 0.0,
    }


def _check_sensor_moved(
    new: AimbatSensor,
    stored: AimbatSensor,
    sourcename: str,
    stored_source: Callable[[], str],
) -> None:
    """Refuse a sensor placed beyond `settings.sensor_coordinate_tolerance`.

    A missing depth counts as 0. Within the tolerance the stored values are
    kept, and a difference is logged.

    Raises:
        ValueError: If the sensor is placed further from the stored one than
            the tolerance, horizontally, in elevation or in depth, or has an
            elevation where the stored one has none or the other way round.
    """
    new_values, stored_values = _sensor_values(new), _sensor_values(stored)
    differing = [
        name for name in new_values if not _same(new_values[name], stored_values[name])
    ]
    if not differing:
        return
    label = f"Sensor {new.identity}"
    moved = ", ".join(
        f"{name} {getattr(new, name)} (stored {getattr(stored, name)})"
        for name in differing
    )
    source = stored_source()
    if (new.elevation is None) != (stored.elevation is None):
        raise ValueError(
            f"{label} in {sourcename} differs from the one read from "
            + f"{source}: {moved}."
        )
    tolerance = settings.sensor_coordinate_tolerance
    horizontal = distance(new, stored)
    vertical = 0.0
    if new.elevation is not None and stored.elevation is not None:
        vertical = abs(new.elevation - stored.elevation)
    depth = abs((new.depth or 0.0) - (stored.depth or 0.0))
    gap = (
        f"{horizontal:.1f} m horizontally, {vertical:.1f} m in elevation and "
        + f"{depth:.1f} m in depth"
    )
    if max(horizontal, vertical, depth) > tolerance:
        raise ValueError(
            f"{label} in {sourcename} is {gap} from the one read from "
            + f"{source}, beyond the tolerance of {tolerance:g} m: {moved}. "
            + "Either the metadata of one data source is wrong, or the sensor "
            + "was moved and needs a new location code. If the two data "
            + "sources describe different instruments that share a location "
            + "code, only one of them can be imported."
        )
    logger.info(
        f"{label} in {sourcename} is {gap} from the one read from "
        + f"{source}. Keeping the stored values."
    )


def _moved_fields(fields: Sequence[str], new: AimbatEvent, stored: AimbatEvent) -> str:
    """List the fields of `new` that differ from `stored`, with both values."""
    return ", ".join(
        f"{name} {getattr(new, name)} (stored {getattr(stored, name)})"
        for name in fields
        if not _same(getattr(new, name), getattr(stored, name))
    )


def _ambiguous_gap_message(
    sourcename: str, new_event: AimbatEvent, stored: AimbatEvent, gap: Timedelta
) -> str:
    return (
        f"Event time conflict: {sourcename} has origin time {new_event.time}, "
        + f"{fmt_timedelta(gap)} from event {stored.id} ({stored.time}). The gap "
        + "is too large for timestamp precision (tolerance "
        + f"{fmt_timedelta(settings.event_duplicate_tolerance)}) and too small "
        + "for an unrelated event (raise threshold "
        + f"{fmt_timedelta(settings.event_duplicate_raise_tolerance)}). This "
        + "usually indicates a timing problem in the source data. If these are "
        + "distinct events, set 'event_duplicate_strict' to skip this check."
    )


def _matching_event(
    session: Session, new_event: AimbatEvent, sourcename: str
) -> AimbatEvent | None:
    """Return the project's event that `new_event` is, if any.

    An exact time match is that event. Otherwise, unless
    `settings.event_duplicate_strict` is set, the closest event within
    `settings.event_duplicate_tolerance` is that event, and one closer than
    `settings.event_duplicate_raise_tolerance` is refused.

    Raises:
        ValueError: If the closest event is beyond the tolerance but closer
            than the raise tolerance.
    """
    stored = session.exec(
        select(AimbatEvent).where(AimbatEvent.time == new_event.time)
    ).one_or_none()
    if stored is not None or settings.event_duplicate_strict:
        return stored

    raise_tolerance = settings.event_duplicate_raise_tolerance
    near = session.exec(
        select(AimbatEvent).where(
            col(AimbatEvent.time).between(
                new_event.time - raise_tolerance, new_event.time + raise_tolerance
            )
        )
    ).all()
    if not near:
        return None
    closest = min(near, key=lambda e: abs(e.time - new_event.time))
    gap = abs(closest.time - new_event.time)
    if gap >= raise_tolerance:
        return None
    if gap > settings.event_duplicate_tolerance:
        raise ValueError(_ambiguous_gap_message(sourcename, new_event, closest, gap))
    logger.info(
        f"{sourcename} has origin time {new_event.time}, {fmt_timedelta(gap)} from "
        + f"event {closest.id} ({closest.time}). Using that event."
    )
    return closest


def _link_event(
    session: Session, new_event: AimbatEvent, sourcename: str
) -> AimbatEvent:
    """Return the project's event that `new_event` is, or add it."""
    stored = _matching_event(session, new_event, sourcename)
    if stored is None:
        logger.debug(f"Adding event {new_event.time}.")
        session.add(new_event)
        return new_event
    _refuse_moved(
        f"Event {stored.time}",
        ("latitude", "longitude", "depth"),
        new_event,
        stored,
        sourcename,
        _stored_source(session, [AimbatSeismogram.event_id == stored.id]),
    )
    return stored


def _link_seismogram(
    session: Session,
    new_seismogram: AimbatSeismogram,
    sensor: AimbatSensor,
    event: AimbatEvent,
    sourcename: str,
    datatype: DataType,
    batch: _Batch,
) -> AimbatSeismogram:
    """Return the project's seismogram of `sourcename`, or add it.

    Raises:
        ValueError: If the stored seismogram is linked to another sensor,
            channel or event, or the event already has a seismogram of the
            station of `sensor` on the same component.
    """
    stored = session.exec(
        select(AimbatSeismogram)
        .join(AimbatDataSource)
        .where(AimbatDataSource.sourcename == sourcename)
    ).one_or_none()
    if stored is not None:
        if (
            stored.sensor_id != sensor.id
            or stored.event_id != event.id
            or stored.channel_code != new_seismogram.channel_code
        ):
            raise ValueError(
                f"Seismogram {stored.id} of {sourcename} is linked to another "
                + "sensor, channel or event. These do not change: delete it "
                + "and add it again."
            )
        return stored

    component = new_seismogram.component
    other = session.exec(
        select(AimbatDataSource.sourcename)
        .join(AimbatSeismogram)
        .join(AimbatSensor)
        .where(AimbatSeismogram.event_id == event.id)
        .where(AimbatSensor.station_id == sensor.station.id)
        .where(AimbatSeismogram.component == component)
    ).first()
    if other is not None:
        raise ValueError(
            f"{sourcename} and {other} both hold component {component} of "
            + f"station {sensor.station.identity} for event {event.time}. A "
            + "project holds one seismogram per event, station and component."
        )

    logger.debug(f"Adding seismogram with data source {sourcename}.")
    new_seismogram.sensor = sensor
    new_seismogram.event = event
    session.add(new_seismogram)
    session.add(
        AimbatDataSource.model_validate(
            {
                "sourcename": sourcename,
                "datatype": datatype,
                "seismogram_id": new_seismogram.id,
            }
        )
    )
    batch.new_seismograms.append(new_seismogram)
    return new_seismogram


def _source_picks(
    picks: Sequence[SourcePick], sourcename: str, phases: frozenset[str] | None
) -> dict[str, Timestamp]:
    """Return the picks of one data source to store, by phase name.

    Times are rounded to the microseconds the project stores them at, so an
    unchanged pick compares equal to its stored time.

    Raises:
        ValueError: If a pick to store has no phase name, or the source gives
            two times for one phase name.
    """
    times: dict[str, tuple[Timestamp, str]] = {}
    for pick in picks:
        name = pick.phase_name
        if phases is not None and name not in phases:
            continue
        if name is None:
            raise ValueError(
                f"{sourcename} has a pick without a phase name in {pick.field}. "
                + "Name it in the data source, or list the phases to store."
            )
        time = pick.time.round("us")
        seen = times.get(name)
        if seen is not None and seen[0] != time:
            raise ValueError(
                f"{sourcename} gives two times for phase {name}: {seen[0]} in "
                + f"{seen[1]} and {time} in {pick.field}."
            )
        times[name] = (time, pick.field)
    return {name: time for name, (time, _) in times.items()}


def _write_picks(
    session: Session,
    seismogram: AimbatSeismogram,
    times: dict[str, Timestamp],
    end_time: Timestamp,
    sourcename: str,
    batch: _Batch,
) -> list[PickChange]:
    """Write the initial picks of one data source by phase name.

    Raises:
        ValueError: If a pick is after `end_time`, the end of its seismogram,
            or another data source of the call gives the pick another time.
    """
    stored = {pick.phase_name: pick for pick in seismogram.picks}
    changes = []
    for name, time in times.items():
        if time > end_time:
            raise ValueError(
                f"{sourcename} has a pick for phase {name} at {time}, after the "
                + f"end of its seismogram ({end_time})."
            )
        written = batch.picks.get((seismogram.id, name))
        if written is not None:
            if written[0] != time:
                raise ValueError(
                    f"{written[1]} and {sourcename} give two times for phase "
                    + f"{name} of seismogram {seismogram.id}: {written[0]} and "
                    + f"{time}."
                )
            continue
        batch.picks[(seismogram.id, name)] = (time, sourcename)
        pick = stored.get(name)
        if pick is not None and pick.time == time:
            continue
        changes.append(
            PickChange(
                seismogram_id=seismogram.id,
                channel=str(seismogram.channel),
                phase_name=name,
                time=time,
                previous=pick.time if pick is not None else None,
                sourcename=sourcename,
            )
        )
        if pick is None:
            session.add(
                AimbatPick.model_validate(
                    {"seismogram_id": seismogram.id, "phase_name": name, "time": time}
                )
            )
        else:
            pick.time = time
    return changes


def _process_datasource(
    session: Session,
    sourcename: str,
    datatype: DataType,
    sensor_id: UUID | None,
    event_id: UUID | None,
    batch: _Batch,
) -> tuple[AddedSource | None, list[PickChange]]:
    """Add one data source, returning what it is linked to and its pick changes.

    What it is linked to is `None` for a data type that creates no
    seismogram.
    """
    with_seismogram = supports_seismogram_creation(datatype)
    records = read_source_records(
        sourcename,
        datatype,
        sensor=sensor_id is None and supports_sensor_creation(datatype),
        event=event_id is None and supports_event_creation(datatype),
        seismogram=with_seismogram,
        picks=with_seismogram,
    )

    sensor: AimbatSensor | None
    if sensor_id is not None:
        sensor = session.get_one(AimbatSensor, sensor_id)
    elif records.sensor is not None:
        sensor = _link_sensor(session, records.sensor, sourcename)
    else:
        sensor = None

    event: AimbatEvent | None
    if event_id is not None:
        event = session.get_one(AimbatEvent, event_id)
    elif records.event is not None:
        event = _link_event(session, records.event, sourcename)
    else:
        event = None

    if records.seismogram is None:
        return None, []
    if sensor is None:
        raise ValueError(
            f"{datatype} does not support sensor creation. Provide a sensor ID."
        )
    if event is None:
        raise ValueError(
            f"{datatype} does not support event creation. Provide an event ID."
        )

    seismogram = _link_seismogram(
        session, records.seismogram, sensor, event, sourcename, datatype, batch
    )
    session.flush()
    times = _source_picks(records.picks, sourcename, batch.phases)
    changes = (
        _write_picks(
            session,
            seismogram,
            times,
            records.end_time if records.end_time is not None else seismogram.end_time,
            sourcename,
            batch,
        )
        if times
        else []
    )
    added = AddedSource(
        sourcename=sourcename,
        seismogram_id=seismogram.id,
        sensor_id=sensor.id,
        station_id=sensor.station.id,
        event_id=event.id,
    )
    return added, changes


def _resolve_seismogram(
    session: Session, record: PickRecord, sourcename: str
) -> AimbatSeismogram:
    """Return the seismogram a pick record names.

    The event is matched by its origin time within
    `settings.event_duplicate_tolerance`, or exactly if
    `settings.event_duplicate_strict` is set.

    Raises:
        ValueError: If the record names no seismogram, or several.
    """
    event_time = record.event_time.round("us")
    if settings.event_duplicate_strict:
        event_filter = col(AimbatEvent.time) == event_time
    else:
        tolerance = settings.event_duplicate_tolerance
        event_filter = col(AimbatEvent.time).between(
            event_time - tolerance, event_time + tolerance
        )
    channel = record.channel
    found = session.exec(
        select(AimbatSeismogram)
        .join(AimbatSensor)
        .join(AimbatStation)
        .join(AimbatEvent)
        .where(AimbatStation.network_code == channel.sensor.station.network_code)
        .where(AimbatStation.station_code == channel.sensor.station.station_code)
        .where(AimbatSensor.location_code == channel.sensor.location_code)
        .where(AimbatSeismogram.channel_code == channel.channel_code)
        .where(event_filter)
    ).all()
    if len(found) == 1:
        return found[0]
    what = (
        f"{sourcename} has a pick for phase {record.pick.phase_name} in "
        + f"{record.pick.field}, for channel {channel} and event "
        + f"{record.event_time},"
    )
    if not found:
        raise ValueError(f"{what} that matches no seismogram in the project.")
    raise ValueError(
        f"{what} that matches {len(found)} seismograms: "
        + ", ".join(str(s.id) for s in found)
        + "."
    )


def _process_pick_source(
    session: Session, sourcename: str, datatype: DataType, batch: _Batch
) -> list[PickChange]:
    """Write the picks of a data source whose picks name their seismograms."""
    by_seismogram: dict[UUID, tuple[AimbatSeismogram, list[SourcePick]]] = {}
    for record in read_pick_records(sourcename, datatype):
        if batch.phases is not None and record.pick.phase_name not in batch.phases:
            continue
        seismogram = _resolve_seismogram(session, record, sourcename)
        by_seismogram.setdefault(seismogram.id, (seismogram, []))[1].append(record.pick)
    changes = []
    for seismogram, picks in by_seismogram.values():
        times = _source_picks(picks, sourcename, batch.phases)
        changes.extend(
            _write_picks(
                session, seismogram, times, seismogram.end_time, sourcename, batch
            )
        )
    return changes


def _create_member_parameters(
    session: Session, seismograms: Sequence[AimbatSeismogram]
) -> None:
    """Create seismogram parameters for new seismograms in the existing phases."""
    event_ids = {s.event_id for s in seismograms}
    if not event_ids:
        return
    phases = session.exec(
        select(AimbatPhase).where(col(AimbatPhase.event_id).in_(event_ids))
    ).all()
    for phase in phases:
        create_member_parameters(session, phase)


def add_data_to_project(
    session: Session,
    data_sources: Sequence[os.PathLike[str] | str],
    data_type: DataType,
    sensor_id: UUID | None = None,
    event_id: UUID | None = None,
    phases: Sequence[str] | None = None,
    dry_run: bool = False,
    on_progress: Callable[[int, int], None] | None = None,
) -> AddDataReport:
    """Add data sources to a project.

    Every data source is read, those already in the project included. Each
    supplies what its data type can: a sensor with its station, an event, a
    seismogram and initial picks. A data type that creates no seismogram
    (`JSON_STATION`, `JSON_EVENT`) adds only its sensor or event. A data
    type whose picks name their own seismograms (`JSON_PICKS`) adds only
    picks, to seismograms already in the project, and is not recorded as a
    data source.

    A station and a sensor are reused by their identities, an event by its
    time (see `settings.event_duplicate_tolerance`), and a seismogram by its
    data source. A stored station keeps the location it was added with. A
    data source is stored by its resolved absolute path, so a relative path
    names the same data source from any working directory. Initial picks
    are written by seismogram and phase name. A new seismogram gets
    seismogram parameters in each existing phase it is a member of. Nothing
    is deleted. A pick that is new or changes time, with a phase name not in
    the IASPEI standard phase list, is stored with a warning in the report.

    Refused, with nothing stored:

    - a reused sensor placed further than
      `settings.sensor_coordinate_tolerance` from the stored one, or a
      reused event whose coordinates differ beyond float32 precision, naming
      both data sources;
    - a data source already in the project, with another sensor, channel
      or event;
    - a second seismogram for an event, station and component;
    - without `phases`, a pick without a phase name;
    - a data source that gives two times for one phase name;
    - two data sources that give different times for one seismogram and
      phase name;
    - a pick that names no seismogram in the project, or several;
    - a pick after the end of its seismogram.

    Args:
        session: Database session.
        data_sources: Data sources to add.
        data_type: Data type of the data sources.
        sensor_id: Existing sensor to link every data source to, instead of
            the sensor read from each source.
        event_id: Existing event to link every data source to, instead of
            the event read from each source.
        phases: Names of the phases whose picks are stored. Other picks,
            those without a name included, are ignored. Without it, every
            pick is stored.
        dry_run: If True, leave the project as it was.
        on_progress: Called as `on_progress(done, total)` after each data
            source.

    Raises:
        FileNotFoundError: If a data source does not exist.
        NoResultFound: If `sensor_id` or `event_id` names no record.
        ValueError: If `sensor_id` or `event_id` is given for a data type
            whose picks name their own seismograms.
        ValueError: If a data source is refused, with a `Data source: <name>`
            note naming it.
        ValidationError: If a record read from a data source, or a name in
            `phases`, is not valid.
    """
    logger.info(f"Adding {len(data_sources)} {data_type} data sources to project.")

    missing = [str(ds) for ds in data_sources if not Path(ds).exists()]
    if missing:
        raise FileNotFoundError("Data source(s) not found: " + ", ".join(missing))
    picks_only = supports_pick_records_reading(data_type)
    if picks_only and (sensor_id is not None or event_id is not None):
        raise ValueError(
            f"{data_type} names the seismogram of each pick. A sensor or event "
            + "ID does not apply."
        )
    if sensor_id is not None and session.get(AimbatSensor, sensor_id) is None:
        raise NoResultFound(f"No sensor found with ID {sensor_id}.")
    if event_id is not None and session.get(AimbatEvent, event_id) is None:
        raise NoResultFound(f"No event found with ID {event_id}.")

    batch = _Batch(
        phases=frozenset(_phase_names.validate_python(list(phases)))
        if phases is not None
        else None
    )
    report = AddDataReport(
        existing_station_ids=set(session.exec(select(AimbatStation.id)).all()),
        existing_sensor_ids=set(session.exec(select(AimbatSensor.id)).all()),
        existing_event_ids=set(session.exec(select(AimbatEvent.id)).all()),
        existing_seismogram_ids=set(session.exec(select(AimbatSeismogram.id)).all()),
    )

    try:
        with session.begin_nested() as nested:
            total = len(data_sources)
            for done, datasource in enumerate(data_sources, start=1):
                sourcename = str(Path(datasource).resolve())
                try:
                    if picks_only:
                        added = None
                        changes = _process_pick_source(
                            session, sourcename, data_type, batch
                        )
                    else:
                        added, changes = _process_datasource(
                            session, sourcename, data_type, sensor_id, event_id, batch
                        )
                except Exception as exc:
                    exc.add_note(f"Data source: {sourcename}")
                    raise
                if added is not None:
                    report.sources.append(added)
                report.pick_changes.extend(changes)
                if on_progress is not None:
                    on_progress(done, total)
            _create_member_parameters(session, batch.new_seismograms)
            session.flush()
            for name in sorted({c.phase_name for c in report.pick_changes}):
                if (warning := phase_name_warning(name)) is not None:
                    logger.warning(warning)
                    report.warnings.append(warning)
            if dry_run:
                nested.rollback()
                logger.info("Dry run complete. Rolling back changes.")
                return report
    except Exception as exc:
        logger.error("Failed to add data. Error: " + exception_message(exc))
        raise

    logger.info("Data added successfully.")
    return report


def get_data_for_event(session: Session, event_id: UUID) -> Sequence[AimbatDataSource]:
    """Return the data sources belonging to the given event.

    Args:
        session: Database session.
        event_id: UUID of the AimbatEvent.

    Returns:
        Sequence of AimbatDataSource objects belonging to the event.
    """

    logger.debug(f"Getting data sources for event {event_id}.")

    statement = (
        select(AimbatDataSource)
        .join(AimbatSeismogram)
        .where(AimbatSeismogram.event_id == event_id)
    )
    return session.exec(statement).all()


def dump_data_table(
    session: Session,
    event_id: UUID | None = None,
    by_alias: bool = False,
    by_title: bool = False,
    exclude: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Return AIMBAT datasources table as a JSON-serialisable list of dicts.

    Args:
        session: Database session.
        event_id: UUID of the event to filter data sources by. If None, all data sources are returned.
        by_alias: Whether to use field aliases.
        by_title: Whether to use field titles (from the Pydantic model) for the
            field names in the output. Mutually exclusive with by_alias.
        exclude: Set of field names to exclude from the output.

    Returns:
        Aimbat datasources table as a list of dicts.
    """
    logger.debug("Dumping AIMBAT datasources table to json.")

    check_field_name_flags(by_alias, by_title)

    if event_id is not None:
        data_source = get_data_for_event(session, event_id)
    else:
        data_source = session.exec(select(AimbatDataSource)).all()

    return dump_models(
        data_source,
        AimbatDataSource,
        by_alias=by_alias,
        by_title=by_title,
        exclude=exclude,
    )
