"""View and manage snapshots of the processing state of phases.

A snapshot captures the parameters of a phase (e.g. time window, bandpass
filter), the processing state of its members (e.g. refined picks), and their
quality, so they can be restored later. Initial picks are observations and
are not captured. `snapshot create` records a checkpoint before experimental
changes, and `snapshot rollback` undoes them.
"""

from pathlib import Path
from typing import Annotated
from uuid import UUID

from cyclopts import App, Parameter, validators

from aimbat.models import AimbatSnapshot

from .common import (
    ConfirmParameters,
    DebugParameter,
    IccsPlotParameters,
    JsonDumpParameters,
    PhaseDebugParameters,
    TableParameters,
    confirm_or_abort,
    handle_issues,
    id_label,
    id_parameter,
    make_note_app,
    print_json_dump,
    print_quality_table,
)

app = App(name="snapshot", help=__doc__, help_format="markdown")
_note = make_note_app(
    "snapshot",
    AimbatSnapshot,
    id_parameter(AimbatSnapshot, help="UUID (or unique prefix) of snapshot."),
)
_quality = App(
    name="quality", help="View snapshot quality metrics.", help_format="markdown"
)
app.command(_note)
app.command(_quality)


@app.command(name="create")
@handle_issues
def cli_snapshot_create(
    comment: str | None = None,
    *,
    phase_parameters: PhaseDebugParameters,
) -> None:
    """Create a new snapshot of the processing state of a phase.

    Saves the current parameters of the phase and the processing state and
    quality of its members, so they can be restored later with `snapshot
    rollback`.

    Args:
        comment: Optional description to help identify this snapshot later.
        phase_parameters: Event, phase and debug mode.
    """
    from aimbat.actions import create_snapshot

    create_snapshot(phase_parameters.phase_id(), comment)


@app.command(name="rollback")
@handle_issues
def cli_snapshot_rollback(
    snapshot_id: Annotated[
        UUID,
        id_parameter(
            AimbatSnapshot,
            help="UUID (or unique prefix) of snapshot to use for rollback.",
        ),
    ],
    *,
    confirm: ConfirmParameters = ConfirmParameters(),
) -> None:
    """Restore the processing state recorded in a snapshot.

    Overwrites the parameters of the snapshot's phase, and the processing
    state and quality of each member recorded in it, with the recorded
    values. ICCS runs and parameter changes made after the snapshot was taken
    are undone. Members added since keep their current values. The restored
    quality counts as valid only while it matches the current parameters and
    initial picks. The snapshot itself is kept, so it can be rolled back to
    again.
    """
    from aimbat.actions import rollback_to_snapshot

    confirm_or_abort(
        "Overwrite current live parameters with this snapshot?", yes=confirm.yes
    )
    rollback_to_snapshot(snapshot_id)


@app.command(name="delete")
@handle_issues
def cli_snapshot_delete(
    snapshot_id: Annotated[
        UUID,
        id_parameter(
            AimbatSnapshot,
            help="UUID (or unique prefix) of snapshot to delete.",
        ),
    ],
    *,
    confirm: ConfirmParameters = ConfirmParameters(),
) -> None:
    """Delete an existing snapshot.

    Only removes the snapshot's frozen parameter and quality records. The
    live processing state is unaffected.
    """
    from aimbat.actions import delete_snapshots

    confirm_or_abort(f"Delete snapshot {snapshot_id}?", yes=confirm.yes)
    delete_snapshots([snapshot_id])


@app.command(name="dump")
@handle_issues
def cli_snapshot_dump(
    *,
    dump_parameters: JsonDumpParameters = JsonDumpParameters(),
) -> None:
    """Dump the contents of the AIMBAT snapshot tables to json."""
    from rich import print_json
    from sqlmodel import Session

    from aimbat.core import (
        dump_phase_parameter_snapshot_table,
        dump_phase_quality_snapshot_table,
        dump_seismogram_parameter_snapshot_table,
        dump_seismogram_quality_snapshot_table,
        dump_snapshot_table,
    )
    from aimbat.db import engine

    with Session(engine) as session:
        data = {
            "snapshots": dump_snapshot_table(
                session, by_alias=dump_parameters.by_alias
            ),
            "phase_parameters": dump_phase_parameter_snapshot_table(
                session, by_alias=dump_parameters.by_alias
            ),
            "seismogram_parameters": dump_seismogram_parameter_snapshot_table(
                session, by_alias=dump_parameters.by_alias
            ),
            "phase_quality": dump_phase_quality_snapshot_table(
                session, by_alias=dump_parameters.by_alias
            ),
            "seismogram_quality": dump_seismogram_quality_snapshot_table(
                session, by_alias=dump_parameters.by_alias
            ),
        }
        print_json(data=data)


@app.command(name="list")
@handle_issues
def cli_snapshot_list(
    *,
    phase_parameters: PhaseDebugParameters,
    raw: Annotated[bool, Parameter(help="Print the table unformatted.")] = False,
) -> None:
    """Print information on the snapshots of a phase."""
    from sqlmodel import Session

    from aimbat.core import dump_snapshot_table
    from aimbat.db import engine
    from aimbat.models import AimbatPhase, AimbatSnapshotRead, phase_label

    from .common import json_to_table

    exclude = {"short_id", "phase_id", "short_phase_id"} if raw else {"id"}
    exclude |= {"phase_id", "short_phase_id"}
    phase_id = phase_parameters.phase_id()

    with Session(engine) as session:
        phase = session.get_one(AimbatPhase, phase_id)
        title = f"Snapshots of phase {phase_label(phase.name, phase.component)}"
        json_to_table(
            data=dump_snapshot_table(
                session, from_read_model=True, phase_id=phase_id, exclude=exclude
            ),
            model=AimbatSnapshotRead,
            title=title,
            raw=raw,
        )


@app.command(name="preview")
@handle_issues
def cli_snapshot_preview(
    snapshot_id: Annotated[
        UUID,
        id_parameter(
            AimbatSnapshot, help="UUID (or unique prefix) of snapshot to preview."
        ),
    ],
    *,
    iccs_plot_parameters: IccsPlotParameters = IccsPlotParameters(),
    as_matrix: Annotated[bool, Parameter(name="matrix")] = False,
    _: DebugParameter = DebugParameter(),
) -> None:
    """Preview the ICCS stack/matrix of a snapshot."""
    from sqlmodel import Session

    from aimbat.core import build_iccs_from_snapshot
    from aimbat.db import engine
    from aimbat.plot import plot_matrix_image, plot_stack

    with Session(engine) as session:
        iccs = build_iccs_from_snapshot(session, snapshot_id).iccs

    if as_matrix:
        plot_matrix_image(
            iccs,
            iccs_plot_parameters.context,
            all_seismograms=iccs_plot_parameters.all_seismograms,
            return_fig=False,
        )
    else:
        plot_stack(
            iccs,
            iccs_plot_parameters.context,
            all_seismograms=iccs_plot_parameters.all_seismograms,
            return_fig=False,
        )


@app.command(name="details")
@handle_issues
def cli_snapshot_details(
    snapshot_id: Annotated[
        UUID,
        id_parameter(
            AimbatSnapshot,
            help="UUID (or unique prefix) of snapshot to show details for.",
        ),
    ],
    *,
    table_parameters: TableParameters = TableParameters(),
) -> None:
    """Print the phase parameters saved in a snapshot."""
    from sqlmodel import Session

    from aimbat.db import engine
    from aimbat.models import AimbatPhaseParametersSnapshot

    from .common import json_to_table

    with Session(engine) as session:
        snapshot = session.get(AimbatSnapshot, snapshot_id)

        if snapshot is None:
            raise ValueError(
                f"Unable to print snapshot parameters: snapshot with id={snapshot_id} not found."
            )

        raw = table_parameters.raw
        label = id_label(session, AimbatSnapshot, snapshot.id, raw=raw)
        title = f"Saved phase parameters in snapshot: {label}"

        parameters_snapshot = snapshot.phase_parameters_snapshot

        json_to_table(
            data=parameters_snapshot.model_dump(
                mode="json", exclude={"id", "snapshot_id"}
            ),
            model=AimbatPhaseParametersSnapshot,
            title=title,
            key_header="Parameter",
        )


@_quality.command(name="dump")
@handle_issues
def cli_snapshot_quality_dump(
    *, dump_parameters: JsonDumpParameters = JsonDumpParameters()
) -> None:
    """Dump snapshot quality statistics to JSON.

    Output can be piped or redirected for use in external tools or scripts.
    """
    from aimbat.core import dump_snapshot_quality_table

    print_json_dump(dump_snapshot_quality_table, by_alias=dump_parameters.by_alias)


@_quality.command(name="list")
@handle_issues
def cli_snapshot_quality_list(
    *,
    phase_parameters: PhaseDebugParameters,
    raw: Annotated[bool, Parameter(help="Print the table unformatted.")] = False,
) -> None:
    """Show aggregated quality statistics for the snapshots of a phase.

    Displays ICCS and MCCC quality metrics (means, SEMs, RMSE) from the frozen
    quality records of each snapshot, as they were frozen.
    """
    from sqlmodel import Session

    from aimbat.core import dump_snapshot_quality_table
    from aimbat.db import engine
    from aimbat.models import AimbatPhase, phase_label

    phase_id = phase_parameters.phase_id()
    with Session(engine) as session:
        phase = session.get_one(AimbatPhase, phase_id)
        title = "Quality statistics for snapshots of phase " + phase_label(
            phase.name, phase.component
        )
        print_quality_table(
            session,
            dump_snapshot_quality_table,
            title=title,
            filter_id=phase_id,
            id_field="phase_id",
            id_columns={"snapshot_id": AimbatSnapshot},
            raw=raw,
        )


@app.command(name="results")
@handle_issues
def cli_snapshot_results(
    snapshot_id: Annotated[
        UUID,
        id_parameter(AimbatSnapshot, help="UUID (or unique prefix) of snapshot."),
    ],
    *,
    output: Annotated[
        Path | None,
        Parameter(
            name="output",
            help="Write results to this JSON file instead of printing to stdout.",
            validator=validators.Path(dir_okay=False),
        ),
    ] = None,
    force: Annotated[
        bool,
        Parameter(help="Overwrite `--output` if it already exists."),
    ] = False,
    dump_parameters: JsonDumpParameters = JsonDumpParameters(),
) -> None:
    """Export the per-member MCCC results of a snapshot as JSON.

    Each row contains the frozen refined pick, ICCS correlation coefficient,
    and MCCC quality metrics of one member. The envelope holds the event, the
    phase and its MCCC RMSE.

    Results are printed to stdout unless `--output` is given, in which case
    they are written to the specified file.
    """
    import json

    from sqlmodel import Session

    from aimbat.core import dump_snapshot_results
    from aimbat.db import engine

    if output is not None and output.exists() and not force:
        raise FileExistsError(f"{output} already exists; pass --force to overwrite.")

    with Session(engine) as session:
        data = dump_snapshot_results(
            session,
            snapshot_id,
            by_alias=dump_parameters.by_alias,
        )

    if output is None:
        from rich import print_json

        print_json(data=data)
    else:
        output.write_text(json.dumps(data, indent=2), encoding="utf-8")


if __name__ == "__main__":
    app()
