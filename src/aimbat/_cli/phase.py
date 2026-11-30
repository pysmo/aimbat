"""View and manage the phases of events.

A phase is one seismic phase of an event on one component (e.g. P on Z, or
SKS on T), and the unit of processing: parameters, quality, snapshots and
the processing state of each member belong to a phase. Its members are the
seismograms of its event whose channel has its component. A phase is added
with `aimbat phase add`, never by importing data.

Commands that act on one phase take `--phase NAME` and `--component
COMPONENT`, or the `DEFAULT_PHASE` and `DEFAULT_COMPONENT` environment
variables. Either may be omitted when the other selects one phase of the
event, and both when the event has only one phase.
"""

import uuid
from typing import Annotated, Literal

from cyclopts import App, Parameter
from sqlmodel import Session, select

from aimbat.models import AimbatEvent, AimbatPhase
from aimbat.types import PhaseParameter

from .common import (
    ConfirmParameters,
    DebugParameter,
    JsonDumpParameters,
    PhaseDebugParameters,
    ProjectValueConverter,
    TableParameters,
    confirm_or_abort,
    event_parameter,
    event_parameter_is_all,
    event_parameter_with_all,
    handle_issues,
    id_label,
    print_json_dump,
    print_quality_table,
    print_warning,
)

__all__ = [
    "cli_phase_add",
    "cli_phase_completed",
    "cli_phase_delete",
    "cli_phase_dump",
    "cli_phase_list",
    "cli_phase_parameter_dump",
    "cli_phase_parameter_get",
    "cli_phase_parameter_list",
    "cli_phase_parameter_set",
    "cli_phase_quality_dump",
    "cli_phase_quality_list",
]

app = App(name="phase", help=__doc__, help_format="markdown")
_parameter = App(
    name="parameter", help="Manage phase parameters.", help_format="markdown"
)
_quality = App(
    name="quality", help="View phase quality metrics.", help_format="markdown"
)
app.command(_parameter)
app.command(_quality)


def _event_title(
    session: Session, subject: str, event_id: uuid.UUID | Literal["all"], *, raw: bool
) -> tuple[str, uuid.UUID | None]:
    """Return a table title and the event to filter by, `None` for all events."""
    from aimbat.core import resolve_event

    if event_parameter_is_all(event_id):
        return f"{subject} for all events", None
    event = resolve_event(session, event_id)
    label = id_label(session, AimbatEvent, event.id, raw=raw)
    return f"{subject} for event: {label}", event.id


@app.command(name="list")
@handle_issues
def cli_phase_list(
    event_id: Annotated[uuid.UUID | Literal["all"], event_parameter_with_all()],
    *,
    table_parameters: TableParameters = TableParameters(),
) -> None:
    """Print a table of the phases of an event or of all events.

    Shows the number of members of each phase, how many of them have an
    initial pick, and whether the phase is marked as completed.
    """
    from aimbat.core import dump_phase_table
    from aimbat.db import engine
    from aimbat.models import AimbatPhaseRead

    from .common import json_to_table

    raw = table_parameters.raw
    exclude = {"short_id", "short_event_id"} if raw else {"id", "event_id"}

    with Session(engine) as session:
        title, filter_id = _event_title(session, "Phases", event_id, raw=raw)
        if filter_id is not None:
            exclude |= {"event_id", "short_event_id"}
        json_to_table(
            data=dump_phase_table(
                session, from_read_model=True, exclude=exclude, event_id=filter_id
            ),
            model=AimbatPhaseRead,
            title=title,
            raw=raw,
        )


@app.command(name="dump")
@handle_issues
def cli_phase_dump(
    *, dump_parameters: JsonDumpParameters = JsonDumpParameters()
) -> None:
    """Dump the contents of the AIMBAT phase table to JSON.

    Output can be piped or redirected for use in external tools or scripts.
    """
    from aimbat.core import dump_phase_table

    print_json_dump(dump_phase_table, by_alias=dump_parameters.by_alias)


@app.command(name="add")
@handle_issues
def cli_phase_add(
    name: Annotated[str, Parameter(converter=ProjectValueConverter("pick_names"))],
    component: Annotated[
        str,
        Parameter(converter=ProjectValueConverter("seismogram_components", upper=True)),
    ],
    *,
    event_id: Annotated[uuid.UUID, event_parameter()],
    _: DebugParameter = DebugParameter(),
) -> None:
    """Add a phase to an event.

    The phase's members are the seismograms of the event on `component`.
    Each member gets default processing parameters, and an automatic
    snapshot of the new phase is taken. An event without seismograms on
    `component` is refused. A name not in the IASPEI standard phase list is
    accepted with a warning.

    Args:
        name: Name of the phase, such as P or SKS.
        component: Component of the phase, such as Z or T.
        event_id: Event to add the phase to.
    """
    from rich.console import Console

    from aimbat.actions import add_phase
    from aimbat.core import phase_name_warning
    from aimbat.db import engine
    from aimbat.models import phase_label

    phase_id = add_phase(event_id, name, component)
    with Session(engine) as session:
        phase = session.get_one(AimbatPhase, phase_id)
        members = len(phase.seismogram_parameters)
        label = phase_label(phase.name, phase.component)
        warning = phase_name_warning(phase.name)
    Console().print(f"Added phase {label} with {members} member(s).")
    if warning is not None:
        print_warning(warning)


@app.command(name="delete")
@handle_issues
def cli_phase_delete(
    *,
    phase_parameters: PhaseDebugParameters,
    confirm: ConfirmParameters = ConfirmParameters(),
) -> None:
    """Delete a phase of an event.

    The phase's parameters, the processing state and quality of its members,
    and its snapshots are deleted with it. Initial picks stay.
    """
    from rich.console import Console

    from aimbat.actions import delete_phases
    from aimbat.db import engine
    from aimbat.models import phase_label

    phase_id = phase_parameters.phase_id()
    with Session(engine) as session:
        phase = session.get_one(AimbatPhase, phase_id)
        label = phase_label(phase.name, phase.component)
    confirm_or_abort(
        f"Delete phase {label}, with its processing state and snapshots?",
        yes=confirm.yes,
    )
    delete_phases([phase_id])
    Console().print(f"Deleted phase {label}.")


@app.command(name="completed")
@handle_issues
def cli_phase_completed(*, phase_parameters: PhaseDebugParameters) -> None:
    """Toggle whether a phase is marked as completed.

    The flag is bookkeeping only and does not affect processing.
    """
    from rich.console import Console

    from aimbat.actions import toggle_phase_completed

    completed = toggle_phase_completed(phase_parameters.phase_id())
    Console().print(
        "Phase marked as completed." if completed else "Phase marked as not completed."
    )


@_parameter.command(name="get")
@handle_issues
def cli_phase_parameter_get(
    name: PhaseParameter, *, phase_parameters: PhaseDebugParameters
) -> None:
    """Get the value of a phase parameter.

    Args:
        name: Phase parameter name.
        phase_parameters: Event, phase and debug mode.
    """
    from aimbat.db import engine

    phase_id = phase_parameters.phase_id()
    with Session(engine) as session:
        parameters = session.get_one(AimbatPhase, phase_id).parameters
        print(parameters.model_dump(mode="json").get(name))


@_parameter.command(name="set")
@handle_issues
def cli_phase_parameter_set(
    name: PhaseParameter, value: str, *, phase_parameters: PhaseDebugParameters
) -> None:
    """Set the value of a phase parameter.

    Args:
        name: Phase parameter name.
        value: New parameter value.
        phase_parameters: Event, phase and debug mode.
    """
    from aimbat.actions import set_phase_parameters

    set_phase_parameters(phase_parameters.phase_id(), {name: value}, validate_iccs=True)


@_parameter.command(name="dump")
@handle_issues
def cli_phase_parameter_dump(
    *,
    dump_parameters: JsonDumpParameters = JsonDumpParameters(),
) -> None:
    """Dump the phase parameter table to JSON."""
    from aimbat.core import dump_phase_parameter_table

    print_json_dump(dump_phase_parameter_table, by_alias=dump_parameters.by_alias)


@_parameter.command(name="list")
@handle_issues
def cli_phase_parameter_list(
    event_id: Annotated[uuid.UUID | Literal["all"], event_parameter_with_all()],
    *,
    table_parameters: TableParameters = TableParameters(),
) -> None:
    """List the processing parameters of the phases of an event or of all events.

    Displays all phase parameters (e.g. time window, bandpass filter
    settings, minimum cc) in a table, one row per phase.
    """
    from aimbat.core import dump_phase_parameter_table
    from aimbat.db import engine
    from aimbat.models import AimbatPhaseParameters, phase_label
    from aimbat.models._format import RichColSpec
    from aimbat.utils import uuid_shortener

    from .common import json_to_table

    raw = table_parameters.raw

    with Session(engine) as session:
        title, filter_id = _event_title(session, "Phase parameters", event_id, raw=raw)
        data = dump_phase_parameter_table(session, event_id=filter_id)
        labels = {
            str(phase.id): phase_label(phase.name, phase.component)
            for phase in session.exec(select(AimbatPhase)).all()
        }

        json_to_table(
            model=AimbatPhaseParameters,
            title=title,
            data=data,
            raw=raw,
            col_specs={
                "id": RichColSpec(
                    formatter=lambda x: uuid_shortener(
                        session, AimbatPhaseParameters, str_uuid=x
                    )
                ),
                "phase_id": RichColSpec(
                    display_title="Phase", formatter=lambda x: labels[str(x)]
                ),
            },
            column_order=["id", "phase_id"],
        )


@_quality.command(name="dump")
@handle_issues
def cli_phase_quality_dump(
    *, dump_parameters: JsonDumpParameters = JsonDumpParameters()
) -> None:
    """Dump phase quality statistics to JSON.

    Output can be piped or redirected for use in external tools or scripts.
    """
    from aimbat.core import dump_phase_quality_table

    print_json_dump(dump_phase_quality_table, by_alias=dump_parameters.by_alias)


@_quality.command(name="list")
@handle_issues
def cli_phase_quality_list(
    event_id: Annotated[uuid.UUID | Literal["all"], event_parameter_with_all()],
    *,
    table_parameters: TableParameters = TableParameters(),
) -> None:
    """Show aggregated quality statistics for the phases of an event or of all events.

    Displays ICCS and MCCC quality metrics (means, SEMs, RMSE) aggregated
    across the members of each phase.
    """
    from aimbat.core import dump_phase_quality_table
    from aimbat.db import engine

    raw = table_parameters.raw

    with Session(engine) as session:
        title, filter_id = _event_title(
            session, "Quality statistics", event_id, raw=raw
        )
        print_quality_table(
            session,
            dump_phase_quality_table,
            title=title,
            filter_id=filter_id,
            id_field="event_id",
            id_columns={"phase_id": AimbatPhase},
            raw=raw,
        )


if __name__ == "__main__":
    app()
