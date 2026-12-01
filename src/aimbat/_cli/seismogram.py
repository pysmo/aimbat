"""View and manage seismograms in the AIMBAT project."""

from typing import Annotated, Literal
from uuid import UUID

from cyclopts import App, Parameter

from aimbat.models import AimbatSeismogram
from aimbat.types import SeismogramParameter

from .common import (
    ConfirmParameters,
    DebugParameter,
    JsonDumpParameters,
    PhaseDebugParameters,
    ProjectValueConverter,
    TableParameters,
    confirm_or_abort,
    event_parameter_is_all,
    event_parameter_with_all,
    event_table_title,
    handle_issues,
    id_parameter,
    make_note_app,
    print_json_dump,
    resolve_seismogram_phase,
)

app = App(name="seismogram", help=__doc__, help_format="markdown")
_note = make_note_app(
    "seismogram",
    AimbatSeismogram,
    id_parameter(AimbatSeismogram, help="UUID (or unique prefix) of seismogram."),
)
parameter = App(
    name="parameter", help="Manage seismogram parameters.", help_format="markdown"
)
app.command(_note)
app.command(parameter)


@app.command(name="delete")
@handle_issues
def cli_seismogram_delete(
    seismogram_id: Annotated[
        UUID,
        id_parameter(
            AimbatSeismogram, help="UUID (or unique prefix) of seismogram to delete."
        ),
    ],
    *,
    confirm: ConfirmParameters = ConfirmParameters(),
) -> None:
    """Delete an existing seismogram.

    Cascades to its data source, initial picks, and its processing state and
    quality in every phase. Snapshots keep their frozen copies of it.
    """
    from aimbat.actions import delete_seismograms

    confirm_or_abort(f"Delete seismogram {seismogram_id}?", yes=confirm.yes)
    delete_seismograms([seismogram_id])


@app.command(name="dump")
@handle_issues
def cli_seismogram_dump(
    *,
    dump_parameters: JsonDumpParameters = JsonDumpParameters(),
) -> None:
    """Dump the contents of the AIMBAT seismogram table to JSON.

    Output can be piped or redirected for use in external tools or scripts.
    """
    from aimbat.core import dump_seismogram_table

    print_json_dump(dump_seismogram_table, by_alias=dump_parameters.by_alias)


@app.command(name="list")
@handle_issues
def cli_seismogram_list(
    event_id: Annotated[UUID | Literal["all"], event_parameter_with_all()],
    *,
    table_parameters: TableParameters = TableParameters(),
) -> None:
    """Print information on the seismograms in an event."""
    from sqlmodel import Session

    from aimbat.core import dump_seismogram_table, resolve_event
    from aimbat.db import engine
    from aimbat.models import AimbatSeismogramRead

    from .common import json_to_table

    if raw := table_parameters.raw:
        exclude = {"short_id", "short_event_id"}
    else:
        exclude = {"id", "event_id"}

    with Session(engine) as session:
        if event_parameter_is_all(event_id):
            title = "AIMBAT seismograms for all events"
            data = dump_seismogram_table(session, from_read_model=True, exclude=exclude)
        else:
            event = resolve_event(session, event_id)
            title = event_table_title(session, event, subject="seismograms", raw=raw)
            exclude.add("event_id" if raw else "short_event_id")
            data = dump_seismogram_table(
                session,
                from_read_model=True,
                event_id=event.id,
                exclude=exclude,
            )

        json_to_table(data, model=AimbatSeismogramRead, title=title, raw=raw)


def _phase_option(help: str) -> Parameter:
    return Parameter(
        name="phase", help=help, converter=ProjectValueConverter("seismogram_phases")
    )


@parameter.command(name="get")
@handle_issues
def cli_seismogram_parameter_get(
    name: SeismogramParameter,
    *,
    seismogram_id: Annotated[
        UUID,
        id_parameter(
            AimbatSeismogram, help="UUID (or unique prefix) of seismogram to query."
        ),
    ],
    phase: Annotated[
        str | None,
        _phase_option(
            "Phase of the seismogram's event on its component. Not needed when"
            + " there is only one."
        ),
    ] = None,
    _: DebugParameter = DebugParameter(),
) -> None:
    """Get the value of a processing parameter of a seismogram in a phase.

    Args:
        name: Name of the seismogram parameter.
        seismogram_id: UUID (or unique prefix) of the seismogram to query.
        phase: Name of the phase.
    """
    from sqlmodel import Session, select

    from aimbat.db import engine
    from aimbat.models import AimbatSeismogramParameters

    phase_id = resolve_seismogram_phase(seismogram_id, phase)
    with Session(engine) as session:
        member = session.exec(
            select(AimbatSeismogramParameters)
            .where(AimbatSeismogramParameters.phase_id == phase_id)
            .where(AimbatSeismogramParameters.seismogram_id == seismogram_id)
        ).one()
        print(member.model_dump(mode="json").get(name))


@parameter.command(name="set")
@handle_issues
def cli_seismogram_parameter_set(
    name: SeismogramParameter,
    value: str,
    *,
    seismogram_id: Annotated[
        UUID,
        id_parameter(
            AimbatSeismogram, help="UUID (or unique prefix) of seismogram to modify."
        ),
    ],
    phase: Annotated[
        str | None,
        _phase_option(
            "Phase of the seismogram's event on its component. Not needed when"
            + " there is only one."
        ),
    ] = None,
    _: DebugParameter = DebugParameter(),
) -> None:
    """Set the value of a processing parameter of a seismogram in a phase.

    Args:
        name: Name of the seismogram parameter.
        value: Value of the seismogram parameter.
        seismogram_id: UUID (or unique prefix) of the seismogram to modify.
        phase: Name of the phase.
    """
    from aimbat.actions import set_seismogram_parameters

    phase_id = resolve_seismogram_phase(seismogram_id, phase)
    set_seismogram_parameters(phase_id, [seismogram_id], {name: value})


@parameter.command(name="reset")
@handle_issues
def cli_seismogram_parameter_reset(
    seismogram_id: Annotated[
        UUID,
        id_parameter(
            AimbatSeismogram,
            help="UUID (or unique prefix) of seismogram to reset parameters for.",
        ),
    ],
    *,
    phase: Annotated[
        str | None,
        _phase_option(
            "Phase of the seismogram's event on its component. Not needed when"
            + " there is only one."
        ),
    ] = None,
    _: DebugParameter = DebugParameter(),
) -> None:
    """Reset the processing parameters of a seismogram in a phase to their defaults."""
    from aimbat.actions import reset_seismogram_parameters

    phase_id = resolve_seismogram_phase(seismogram_id, phase)
    reset_seismogram_parameters(phase_id, [seismogram_id])


@parameter.command(name="dump")
@handle_issues
def cli_seismogram_parameter_dump(
    *,
    phase_parameters: PhaseDebugParameters,
    by_alias: Annotated[
        bool,
        Parameter(
            name="alias",
            help="Dump records using their alias instead of attribute names.",
        ),
    ] = False,
) -> None:
    """Dump the seismogram parameters of the members of a phase to json."""
    from aimbat.core import dump_seismogram_parameter_table

    phase_id = phase_parameters.phase_id()
    print_json_dump(
        lambda session, by_alias: dump_seismogram_parameter_table(
            session, phase_id, by_alias=by_alias
        ),
        by_alias=by_alias,
    )


@parameter.command(name="list")
@handle_issues
def cli_seismogram_parameter_list(
    *,
    phase_parameters: PhaseDebugParameters,
    raw: Annotated[bool, Parameter(help="Print the table unformatted.")] = False,
) -> None:
    """List the members of a phase with their processing state and quality.

    Displays per-member values (initial pick, `select`, `flip`, the refined
    pick relative to the initial pick, and the quality values that are
    valid for the current parameters). Use `seismogram parameter set` to
    modify individual values.
    """
    from sqlmodel import Session

    from aimbat.core import dump_seismogram_parameter_table
    from aimbat.db import engine
    from aimbat.models import AimbatPhase, AimbatSeismogramParametersRead, phase_label

    from .common import json_to_table

    phase_id = phase_parameters.phase_id()
    # The title names the phase.
    exclude = {"phase_id", "event_time", "phase_name", "component"} | (
        {"short_seismogram_id"} if raw else {"seismogram_id"}
    )
    with Session(engine) as session:
        phase = session.get_one(AimbatPhase, phase_id)
        title = f"Members of phase {phase_label(phase.name, phase.component)}"
        json_to_table(
            data=dump_seismogram_parameter_table(
                session, phase_id, from_read_model=True, exclude=exclude
            ),
            model=AimbatSeismogramParametersRead,
            title=title,
            raw=raw,
        )


if __name__ == "__main__":
    app()
