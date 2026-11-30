"""View and delete initial picks.

An initial pick is the observed arrival time of one phase on one seismogram,
read from a data source by `aimbat data add`. Picks are not edited in AIMBAT:
a wrong pick is fixed in its data source and added again.
"""

from typing import Annotated, Literal
from uuid import UUID

from cyclopts import App, Parameter

from aimbat.models import AimbatPick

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

app = App(name="pick", help=__doc__, help_format="markdown")


@app.command(name="delete")
@handle_issues
def cli_pick_delete(
    pick_id: Annotated[
        UUID,
        id_parameter(AimbatPick, help="UUID (or unique prefix) of pick to delete."),
    ],
    *,
    confirm: ConfirmParameters = ConfirmParameters(),
) -> None:
    """Delete an initial pick.

    The seismogram's parameters in its phases are left as they are. The next
    `aimbat data add` of the pick's data source writes the pick again.
    """
    from aimbat.actions import delete_picks

    confirm_or_abort(f"Delete pick {pick_id}?", yes=confirm.yes)
    delete_picks([pick_id])


@app.command(name="dump")
@handle_issues
def cli_pick_dump(
    *, dump_parameters: JsonDumpParameters = JsonDumpParameters()
) -> None:
    """Dump the contents of the AIMBAT pick table to JSON.

    Output can be piped or redirected for use in external tools or scripts.
    """
    from aimbat.core import dump_pick_table

    print_json_dump(dump_pick_table, by_alias=dump_parameters.by_alias)


@app.command(name="list")
@handle_issues
def cli_pick_list(
    event_id: Annotated[UUID | Literal["all"], event_parameter_with_all()],
    *,
    summary: Annotated[
        bool,
        Parameter(
            help="Print the number of seismograms with a pick per phase name and"
            + " component, instead of the picks."
        ),
    ] = False,
    table_parameters: TableParameters = TableParameters(),
) -> None:
    """Print the initial picks of the seismograms in an event."""
    from sqlmodel import Session

    from aimbat.core import dump_pick_summary, dump_pick_table, resolve_event
    from aimbat.db import engine
    from aimbat.models import AimbatPickRead, AimbatPickSummary

    from .common import json_to_table

    raw = table_parameters.raw
    model: type[AimbatPickRead | AimbatPickSummary]
    if summary:
        model, subject = AimbatPickSummary, "pick summary"
        exclude = {"short_event_id"} if raw else {"event_id"}
    else:
        model, subject = AimbatPickRead, "picks"
        exclude = (
            {"short_id", "short_seismogram_id"} if raw else {"id", "seismogram_id"}
        )

    with Session(engine) as session:
        if event_parameter_is_all(event_id):
            title = f"AIMBAT {subject} for all events"
            selected = None
        else:
            event = resolve_event(session, event_id)
            title = event_table_title(session, event, subject=subject, raw=raw)
            selected = event.id
            if summary:
                exclude = {"event_id", "short_event_id"}
        if summary:
            data = dump_pick_summary(session, exclude=exclude, event_id=selected)
        else:
            data = dump_pick_table(
                session, from_read_model=True, exclude=exclude, event_id=selected
            )

        json_to_table(data, model=model, title=title, raw=raw)


if __name__ == "__main__":
    app()
