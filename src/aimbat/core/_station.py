"""Functions for managing and querying stations in AIMBAT."""

from collections.abc import Sequence
from typing import Any, Literal, overload
from uuid import UUID

from sqlalchemy.exc import NoResultFound
from sqlmodel import Session, select

from aimbat.logger import logger
from aimbat.models import (
    AimbatEvent,
    AimbatSeismogram,
    AimbatSensor,
    AimbatStation,
    AimbatStationRead,
    undefer_counts,
)
from aimbat.utils import check_field_name_flags, dump_models

from ._session import flush_deletes

__all__ = [
    "delete_station",
    "dump_station_table",
    "get_stations_in_event",
]


def delete_station(session: Session, station_id: UUID) -> None:
    """Delete an AimbatStation, with its sensors and seismograms, from the database.

    Args:
        session: Database session.
        station_id: ID of the station to delete.

    Raises:
        NoResultFound: If no station with the given ID is found.
    """

    logger.info(f"Deleting station with id={station_id}.")

    station = session.get(AimbatStation, station_id)
    if station is None:
        raise NoResultFound(f"No AimbatStation found with {station_id=}")

    session.delete(station)
    flush_deletes(session)


@overload
def get_stations_in_event(
    session: Session, event_id: UUID, as_json: Literal[False] = ...
) -> Sequence[AimbatStation]: ...


@overload
def get_stations_in_event(
    session: Session, event_id: UUID, as_json: Literal[True]
) -> list[dict[str, Any]]: ...


def get_stations_in_event(
    session: Session, event_id: UUID, as_json: bool = False
) -> Sequence[AimbatStation] | list[dict[str, Any]]:
    """Get the stations with a seismogram of a particular event.

    Args:
        session: Database session.
        event_id: ID of the event to get stations for.
        as_json: Whether to return the result as JSON.

    Returns:
        Stations of the event, as ORM model instances or as a JSON-serialisable
        list of dicts depending on `as_json`.

    Raises:
        NoResultFound: If no event with the given ID is found.
    """
    logger.debug(f"Getting stations for event: {event_id}.")

    if session.get(AimbatEvent, event_id) is None:
        raise NoResultFound(f"Unable to find event with {event_id=}")

    statement = (
        select(AimbatStation)
        .distinct()
        .join(AimbatSensor)
        .join(AimbatSeismogram)
        .where(AimbatSeismogram.event_id == event_id)
        # Only the read model reads the counts.
        .options(*(undefer_counts(AimbatStation) if as_json else ()))
    )

    logger.debug(f"Executing query: {statement}")
    results = session.exec(statement).all()

    if not as_json:
        return results

    read_stations = [
        AimbatStationRead.from_station(station=s, session=session) for s in results
    ]
    return dump_models(read_stations, AimbatStationRead)


def dump_station_table(
    session: Session,
    from_read_model: bool = False,
    by_alias: bool = False,
    by_title: bool = False,
    exclude: set[str] | None = None,
    event_id: UUID | None = None,
) -> list[dict[str, Any]]:
    """Create a JSON serialisable dict from the AimbatStation table data.

    Args:
        session: Database session.
        from_read_model: Whether to dump from the read model (True) or the ORM model.
        by_alias: Whether to use serialisation aliases for the field names in the output.
        by_title: Whether to use titles for the field names in the output (only
            applicable when from_read_model is True). Mutually exclusive with by_alias.
        exclude: Set of field names to exclude from the output.
        event_id: Event whose stations to dump. All stations if `None`.

    Returns:
        List of dicts representing the stations, built from the read model
        when `from_read_model` is True or from the ORM model otherwise.

    Raises:
        ValueError: If both `by_alias` and `by_title` are True.
        ValueError: If `by_title` is True but `from_read_model` is False.
    """

    check_field_name_flags(by_alias, by_title, from_read_model)

    logger.debug("Dumping AIMBAT station table to json.")

    statement = select(AimbatStation)
    if event_id is not None:
        statement = (
            statement.join(AimbatSensor)
            .join(AimbatSeismogram)
            .where(AimbatSeismogram.event_id == event_id)
            .distinct()
        )
    # Only the read model reads the counts.
    statement = statement.options(
        *(undefer_counts(AimbatStation) if from_read_model else ())
    )

    stations = session.exec(statement).all()

    if from_read_model:
        read_stations = [
            AimbatStationRead.from_station(station=s, session=session) for s in stations
        ]
        return dump_models(
            read_stations,
            AimbatStationRead,
            by_alias=by_alias,
            by_title=by_title,
            exclude=exclude,
        )

    return dump_models(stations, AimbatStation, by_alias=by_alias, exclude=exclude)
