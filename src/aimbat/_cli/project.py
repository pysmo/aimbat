"""Manage AIMBAT projects.

This command manages projects. By default, the project consists
of a file called `aimbat.db` in the current working directory. All aimbat
commands must be executed from the same directory. The location (and name) of
the project file may also be specified by setting the `AIMBAT_PROJECT`
environment variable to the desired filename. Alternatively, `aimbat` can be
executed with a database url directly.
"""

from typing import Annotated
from uuid import UUID

from cyclopts import App

from .common import (
    ConfirmParameters,
    DebugParameter,
    confirm_or_abort,
    event_parameter,
    handle_issues,
)

app = App(name="project", help=__doc__, help_format="markdown")


@app.command(name="create")
@handle_issues
def cli_project_create(*, _: DebugParameter = DebugParameter()) -> None:
    """Create a new AIMBAT project in the current directory.

    Initialises a new project database (`aimbat.db` by default). Run this
    once before adding data with `aimbat data add`.
    """
    from aimbat.core import create_project
    from aimbat.db import engine

    create_project(engine)


@app.command(name="delete")
@handle_issues
def cli_project_delete(*, confirm: ConfirmParameters = ConfirmParameters()) -> None:
    """Delete the AIMBAT project database.

    Does not delete the underlying seismogram data source files.
    """
    from aimbat.core import delete_project
    from aimbat.db import engine

    confirm_or_abort("Delete the AIMBAT project database?", yes=confirm.yes)
    delete_project(engine)


@app.command(name="info")
@handle_issues
def cli_project_info(
    event_id: Annotated[UUID | None, event_parameter()] = None,
    *,
    _: DebugParameter = DebugParameter(),
) -> None:
    """Show information on an existing project."""

    from rich.console import Console
    from rich.panel import Panel
    from rich.table import Table
    from sqlalchemy.exc import NoResultFound
    from sqlmodel import Session, select

    import aimbat.core._station as station
    from aimbat.core import get_completed_phases, resolve_event
    from aimbat.core._project import _project_exists
    from aimbat.db import engine
    from aimbat.models import AimbatEvent, AimbatPhase, AimbatSeismogram, AimbatStation

    if not _project_exists(engine):
        raise RuntimeError(
            'No AIMBAT project found. Try running "aimbat project create" first.'
        )

    with Session(engine) as session:
        grid = Table.grid(expand=False)
        grid.add_column()
        grid.add_column(justify="left")
        if engine.driver == "pysqlite":
            if engine.url.database == ":memory:":
                grid.add_row("AIMBAT Project: ", "in-memory database")
            else:
                grid.add_row("AIMBAT Project File: ", str(engine.url.database))

        events = len(session.exec(select(AimbatEvent)).all())
        phases = len(session.exec(select(AimbatPhase)).all())
        completed_phases = len(get_completed_phases(session))
        stations = len(session.exec(select(AimbatStation)).all())
        seismograms = len(session.exec(select(AimbatSeismogram)).all())

        grid.add_row("Number of Events: ", str(events))
        grid.add_row(
            "Number of Phases (total/completed): ",
            f"({phases}/{completed_phases})",
        )

        try:
            target_event = resolve_event(session, event_id)
            target_event_id = target_event.id
            active_stations = len(
                station.get_stations_in_event(session, target_event.id)
            )
            seismograms_in_event = len(target_event.seismograms)
            phases_in_event = len(target_event.phases)
        except (NoResultFound, ValueError, RuntimeError):
            target_event_id = None
            active_stations = None
            seismograms_in_event = None
            phases_in_event = None

        def _fmt(value: int | UUID | None) -> str:
            return "—" if value is None else str(value)

        event_label = "Selected Event ID: "
        grid.add_row(event_label, _fmt(target_event_id))
        grid.add_row(
            "Number of Stations in Project (total/selected event): ",
            f"({stations}/{_fmt(active_stations)})",
        )

        grid.add_row(
            "Number of Seismograms in Project (total/selected event): ",
            f"({seismograms}/{_fmt(seismograms_in_event)})",
        )
        grid.add_row("Number of Phases in Selected Event: ", _fmt(phases_in_event))

        console = Console()
        console.print(
            Panel(grid, title="Project Info", title_align="left", border_style="dim")
        )


if __name__ == "__main__":
    app()
