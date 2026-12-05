"""Functions for managing and querying sensors in AIMBAT."""

from typing import Any
from uuid import UUID

from sqlalchemy.exc import NoResultFound
from sqlmodel import Session, col, select

from aimbat.logger import logger
from aimbat.models import (
    AimbatSeismogram,
    AimbatSensor,
    AimbatSensorRead,
    AimbatStation,
    undefer_counts,
)
from aimbat.utils import check_field_name_flags, dump_models

from ._session import flush_deletes

__all__ = ["delete_sensor", "dump_sensor_table"]


def delete_sensor(session: Session, sensor_id: UUID) -> None:
    """Delete an AimbatSensor, with its seismograms, from the database.

    The station of the sensor is kept.

    Args:
        session: Database session.
        sensor_id: ID of the sensor to delete.

    Raises:
        NoResultFound: If no sensor with the given ID is found.
    """
    logger.info(f"Deleting sensor with id={sensor_id}.")

    sensor = session.get(AimbatSensor, sensor_id)
    if sensor is None:
        raise NoResultFound(f"No AimbatSensor found with {sensor_id=}")

    session.delete(sensor)
    flush_deletes(session)


def dump_sensor_table(
    session: Session,
    from_read_model: bool = False,
    by_alias: bool = False,
    by_title: bool = False,
    exclude: set[str] | None = None,
    event_id: UUID | None = None,
    station_id: UUID | None = None,
) -> list[dict[str, Any]]:
    """Create a JSON serialisable list of dicts from the AimbatSensor table data.

    Sensors are sorted by their codes.

    Args:
        session: Database session.
        from_read_model: Whether to dump from the read model (True) or the ORM model.
        by_alias: Whether to use serialisation aliases for the field names in the output.
        by_title: Whether to use titles for the field names in the output (only
            applicable when from_read_model is True). Mutually exclusive with by_alias.
        exclude: Set of field names to exclude from the output.
        event_id: Event whose sensors to dump. All sensors if `None`.
        station_id: Station whose sensors to dump. All stations if `None`.

    Raises:
        ValueError: If both `by_alias` and `by_title` are True.
        ValueError: If `by_title` is True but `from_read_model` is False.
    """
    check_field_name_flags(by_alias, by_title, from_read_model)

    logger.debug("Dumping AIMBAT sensor table to json.")

    statement = (
        select(AimbatSensor)
        .join(AimbatStation)
        .order_by(
            col(AimbatStation.network_code),
            col(AimbatStation.station_code),
            col(AimbatSensor.location_code),
        )
    )
    if event_id is not None:
        statement = (
            statement.join(AimbatSeismogram)
            .where(AimbatSeismogram.event_id == event_id)
            .distinct()
        )
    if station_id is not None:
        statement = statement.where(AimbatSensor.station_id == station_id)
    # Only the read model reads the counts.
    statement = statement.options(
        *(undefer_counts(AimbatSensor) if from_read_model else ())
    )

    sensors = session.exec(statement).all()

    if from_read_model:
        read_sensors = [
            AimbatSensorRead.from_sensor(sensor=s, session=session) for s in sensors
        ]
        return dump_models(
            read_sensors,
            AimbatSensorRead,
            by_alias=by_alias,
            by_title=by_title,
            exclude=exclude,
        )

    return dump_models(sensors, AimbatSensor, by_alias=by_alias, exclude=exclude)
