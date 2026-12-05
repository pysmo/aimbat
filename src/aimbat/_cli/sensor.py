"""View and manage sensors.

A sensor is one location code of a station. It holds its own location,
elevation and depth, which may differ from those of its station.
"""

from typing import Annotated, Literal
from uuid import UUID

from cyclopts import App

from aimbat.models import AimbatSensor

from .common import (
    ConfirmParameters,
    JsonDumpParameters,
    TableParameters,
    confirm_or_abort,
    event_parameter_is_all,
    event_parameter_with_all,
    event_table_title,
    handle_issues,
    id_parameter,
    print_json_dump,
)

app = App(name="sensor", help=__doc__, help_format="markdown")


@app.command(name="delete")
@handle_issues
def cli_sensor_delete(
    sensor_id: Annotated[
        UUID,
        id_parameter(AimbatSensor, help="UUID (or unique prefix) of sensor to delete."),
    ],
    *,
    confirm: ConfirmParameters = ConfirmParameters(),
) -> None:
    """Delete an existing sensor.

    Cascades to every seismogram recorded by this sensor across all events,
    including their data sources, initial picks, and processing state and
    quality in every phase. The station is kept. Snapshots keep their frozen
    copies.
    """
    from sqlmodel import Session

    from aimbat.actions import delete_sensors
    from aimbat.db import engine

    with Session(engine) as session:
        sensor = session.get(AimbatSensor, sensor_id)
        if sensor is None:
            raise ValueError(f"Sensor with ID {sensor_id} not found.")
        label = str(sensor.identity)
        seismograms = sensor.seismogram_count

    confirm_or_abort(
        f"Delete sensor {label} with its {seismograms} seismogram(s)?",
        yes=confirm.yes,
    )
    delete_sensors([sensor_id])


@app.command(name="dump")
@handle_issues
def cli_sensor_dump(
    *, dump_parameters: JsonDumpParameters = JsonDumpParameters()
) -> None:
    """Dump the contents of the AIMBAT sensor table to JSON.

    Output can be piped or redirected for use in external tools or scripts.
    """
    from aimbat.core import dump_sensor_table

    print_json_dump(dump_sensor_table, by_alias=dump_parameters.by_alias)


@app.command(name="list")
@handle_issues
def cli_sensor_list(
    event_id: Annotated[UUID | Literal["all"], event_parameter_with_all()],
    *,
    table_parameters: TableParameters = TableParameters(),
) -> None:
    """Print information on the sensors used in an event."""
    from sqlmodel import Session

    from aimbat.core import dump_sensor_table, resolve_event
    from aimbat.db import engine
    from aimbat.models import AimbatSensorRead

    from .common import json_to_table

    if raw := table_parameters.raw:
        exclude = {"short_id", "short_station_id"}
    else:
        exclude = {"id", "station_id"}

    with Session(engine) as session:
        if event_parameter_is_all(event_id):
            data = dump_sensor_table(session, from_read_model=True, exclude=exclude)
            title = "AIMBAT sensors for all events"
        else:
            event = resolve_event(session, event_id)
            data = dump_sensor_table(
                session,
                event_id=event.id,
                from_read_model=True,
                exclude={"seismogram_count", "event_count"} | exclude,
            )
            title = event_table_title(session, event, subject="sensors", raw=raw)

        json_to_table(data, model=AimbatSensorRead, title=title, raw=raw)


if __name__ == "__main__":
    app()
