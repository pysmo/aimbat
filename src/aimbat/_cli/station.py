"""View and manage stations."""

from typing import Annotated, Literal
from uuid import UUID

from cyclopts import App, Parameter

from aimbat.models import AimbatStation

from .common import (
    ConfirmParameters,
    DebugParameter,
    JsonDumpParameters,
    ProjectValueConverter,
    TableParameters,
    confirm_or_abort,
    default_component,
    event_parameter_is_all,
    event_parameter_with_all,
    event_table_title,
    handle_issues,
    id_parameter,
    make_note_app,
    print_json_dump,
)

app = App(name="station", help=__doc__, help_format="markdown")
_note = make_note_app(
    "station",
    AimbatStation,
    id_parameter(AimbatStation, help="UUID (or unique prefix) of station."),
)
app.command(_note)


@app.command(name="delete")
@handle_issues
def cli_station_delete(
    station_id: Annotated[
        UUID,
        id_parameter(
            AimbatStation,
            help="UUID (or unique prefix) of station to delete.",
        ),
    ],
    *,
    confirm: ConfirmParameters = ConfirmParameters(),
) -> None:
    """Delete an existing station.

    Cascades to every sensor of this station and every seismogram recorded at
    it across all events, including their data sources, initial picks, and
    processing state and quality in every phase. Snapshots keep their frozen
    copies.
    """
    from sqlmodel import Session

    from aimbat.actions import delete_stations
    from aimbat.db import engine

    with Session(engine) as session:
        station = session.get(AimbatStation, station_id)
        if station is None:
            raise ValueError(f"Station with ID {station_id} not found.")
        label = str(station.identity)
        sensors = station.sensor_count
        seismograms = station.seismogram_count

    confirm_or_abort(
        f"Delete station {label} with its {sensors} sensor(s) and "
        + f"{seismograms} seismogram(s)?",
        yes=confirm.yes,
    )
    delete_stations([station_id])


@app.command(name="plotseis")
@handle_issues
def cli_station_seismograms_plot(
    station_id: Annotated[
        UUID,
        id_parameter(
            AimbatStation,
            help="UUID (or unique prefix) of station to plot seismograms for.",
        ),
    ],
    *,
    component: Annotated[
        str | None,
        Parameter(
            name="component",
            help=(
                "Component of the seismograms to plot (Z, T, Q, ...). Defaults"
                + " to `DEFAULT_COMPONENT`, and to every component when that is"
                + " not set."
            ),
            converter=ProjectValueConverter("seismogram_components", upper=True),
        ),
    ] = None,
    _: DebugParameter = DebugParameter(),
) -> None:
    """Plot input seismograms for events recorded at this station."""
    from sqlmodel import Session

    from aimbat.db import engine
    from aimbat.models import AimbatStation
    from aimbat.plot import plot_seismograms, show_figure

    with Session(engine) as session:
        station = session.get(AimbatStation, station_id)
        if station is None:
            raise ValueError(f"Station with ID {station_id} not found.")
        fig, _axes = plot_seismograms(
            station, return_fig=True, component=default_component(None, component)
        )

    show_figure(fig)


@app.command(name="dump")
@handle_issues
def cli_station_dump(
    *, dump_parameters: JsonDumpParameters = JsonDumpParameters()
) -> None:
    """Dump the contents of the AIMBAT station table to JSON.

    Output can be piped or redirected for use in external tools or scripts.
    """
    from aimbat.core import dump_station_table

    print_json_dump(dump_station_table, by_alias=dump_parameters.by_alias)


@app.command(name="list")
@handle_issues
def cli_station_list(
    event_id: Annotated[UUID | Literal["all"], event_parameter_with_all()],
    *,
    table_parameters: TableParameters = TableParameters(),
) -> None:
    """Print information on the stations used in an event."""
    from sqlmodel import Session

    from aimbat.core import dump_station_table, resolve_event
    from aimbat.db import engine
    from aimbat.logger import logger
    from aimbat.models import AimbatStationRead

    from .common import json_to_table

    if raw := table_parameters.raw:
        exclude = {"short_id"}
    else:
        exclude = {"id"}

    with Session(engine) as session:
        if event_parameter_is_all(event_id):
            logger.debug("Selecting all AIMBAT stations.")
            data = dump_station_table(session, from_read_model=True, exclude=exclude)
            title = "AIMBAT stations for all events"
        else:
            logger.debug("Selecting AIMBAT stations used by event.")
            event = resolve_event(session, event_id)
            data = dump_station_table(
                session,
                event_id=event.id,
                from_read_model=True,
                exclude={"seismogram_count", "event_count"} | exclude,
            )
            title = event_table_title(session, event, subject="stations", raw=raw)

        json_to_table(data, model=AimbatStationRead, title=title, raw=raw)


if __name__ == "__main__":
    app()
