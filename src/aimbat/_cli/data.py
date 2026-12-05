"""Manage data sources in an AIMBAT project.

A *data source* is where AIMBAT reads seismogram waveforms and metadata from.
Every current data type is a file, but a data source need not be one; it is
identified by an opaque `sourcename`. When a data source is added, AIMBAT
extracts and stores the associated station, event, and seismogram records in
the project database, provided the data type supports it.

**Supported data types** (`--type`):

- `sac` *(default)*: SAC waveform file. Extracts station, event, and seismogram
  data automatically.
- `json_station`: JSON file containing station metadata only. No seismogram is
  created.
- `json_event`: JSON file containing event metadata only. No seismogram is
  created.
- `json_picks`: JSON file containing initial picks for seismograms already in
  the project. Each pick names its seismogram by station codes and event
  origin time. The file is not recorded as a data source.

**Typical workflow:**

```bash
aimbat project create
aimbat data add *.sac
aimbat event list          # list events created from SAC headers
```

Re-adding a data source that is already in the project reuses its records
and writes its initial picks again.

**Initial picks** are read from the SAC `a` and `t0` to `t9` headers. A pick
is named by the label in its `k` header, and an unlabelled `a` is P. A data
source with an unnamed pick is refused unless `--phases` lists the phases to
store. A `json_picks` file names the phase of each pick.

**Refused**, with nothing from the command stored:

- a sensor placed further from the stored one than
  `sensor_coordinate_tolerance`, or an event whose coordinates differ from
  the stored one;
- a data source already in the project, with another sensor, channel or
  event;
- a second seismogram for one event, station and component;
- two times for one seismogram and phase, from one data source or from two;
- a pick that matches no seismogram in the project, or several;
- a pick after the end of its seismogram.

**Near-duplicate events**: two origin times that differ by less than
`event_duplicate_tolerance` (precision loss upstream, such as the 32-bit
float of SAC's `o` header) are one event, and the stored event is used. A
gap between `event_duplicate_tolerance` and `event_duplicate_raise_tolerance`
is refused as a likely timing problem in the data. `event_duplicate_strict`
turns both checks off, and only an exact origin time is then the same event.

Importing data creates no phases. A phase is added with `aimbat phase add`,
which takes a snapshot of its starting state. A new seismogram gets
seismogram parameters in each phase it is a member of.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal

from cyclopts import App, Parameter, validators
from sqlmodel import Session

from aimbat.io import DataType

from .common import (
    ConfirmParameters,
    DebugParameter,
    JsonDumpParameters,
    TableParameters,
    confirm_or_abort,
    event_parameter_is_all,
    event_parameter_with_all,
    handle_issues,
    print_json_dump,
    print_warning,
    use_event_parameter,
    use_sensor_parameter,
)

if TYPE_CHECKING:
    from aimbat.actions import AddDataResult, PruneResult

app = App(name="data", help=__doc__, help_format="markdown")


def _format_added_skipped(
    label: str, ids: set[uuid.UUID], new_ids: set[uuid.UUID]
) -> str:
    """Format one `N label(s) added, M skipped` clause of the dry-run summary.

    Args:
        label: Singular noun for the entity kind, e.g. `"station"`.
        ids: Distinct IDs of that kind touched by the ingestion call.
        new_ids: Those of `ids` that did not exist beforehand.
    """
    added = len(new_ids)
    return f"{added} {label}(s) added, {len(ids) - added} skipped"


def _print_dry_run_results(result: AddDataResult) -> None:
    """Print what a dry run would add: records, totals and initial picks."""
    from pydantic import BaseModel, Field

    from aimbat.types import PydanticTimestamp

    from .common import json_to_table

    if result.sources:
        _print_dry_run_sources(result)

    class _DryRunPick(BaseModel):
        source: str = Field(title="Source")
        channel: str = Field(title="Channel")
        phase: str = Field(title="Phase")
        time: PydanticTimestamp = Field(title="Time")
        previous: PydanticTimestamp | None = Field(title="Stored time")

    json_to_table(
        [
            {
                "source": change.sourcename,
                "channel": change.channel,
                "phase": change.phase_name,
                "time": change.time,
                "previous": change.previous,
            }
            for change in result.pick_changes
        ],
        model=_DryRunPick,
        title="Dry Run: Initial picks that are new or change time",
    )


def _print_dry_run_sources(result: AddDataResult) -> None:
    """Print the records the data sources would add, and the totals."""
    from pydantic import BaseModel, Field
    from rich.console import Console

    from .common import json_to_table

    class _DryRunRow(BaseModel):
        source: str = Field(title="Source")
        station: bool = Field(title="Station")
        sensor: bool = Field(title="Sensor")
        event: bool = Field(title="Event")
        seismogram: bool = Field(title="Seismogram")

    json_to_table(
        [
            {
                "source": source.sourcename,
                "station": source.new_station,
                "sensor": source.new_sensor,
                "event": source.new_event,
                "seismogram": source.new_seismogram,
            }
            for source in result.sources
        ],
        model=_DryRunRow,
        title="Dry Run: Data to be added",
    )
    # Counted over distinct entities, not over data sources: many sources
    # routinely resolve to one station or one event (a whole event's worth of
    # SAC files is the normal case), and counting per source reported that as
    # one station added per file.
    sources = result.sources
    console = Console()
    console.print(
        "\n"
        + ". ".join(
            _format_added_skipped(label, ids, new_ids)
            for label, ids, new_ids in (
                (
                    "station",
                    {s.station_id for s in sources},
                    {s.station_id for s in sources if s.new_station},
                ),
                (
                    "sensor",
                    {s.sensor_id for s in sources},
                    {s.sensor_id for s in sources if s.new_sensor},
                ),
                (
                    "event",
                    {s.event_id for s in sources},
                    {s.event_id for s in sources if s.new_event},
                ),
                (
                    "seismogram",
                    {s.seismogram_id for s in sources},
                    {s.seismogram_id for s in sources if s.new_seismogram},
                ),
            )
        )
        + "."
    )


@app.command(name="add")
@handle_issues
def cli_data_add(
    data_sources: Annotated[
        list[Path],
        Parameter(
            name="sources",
            help="One or more data source paths to add.",
            consume_multiple=1,
            negative_iterable=(),
            validator=validators.Path(exists=True, dir_okay=False),
        ),
    ],
    *,
    data_type: Annotated[
        DataType,
        Parameter(
            name="type",
            help=(
                "Format of the data sources. Determines which metadata (sensor, "
                + "event, seismogram) can be extracted automatically."
            ),
        ),
    ] = DataType.SAC,
    sensor_id: Annotated[uuid.UUID | None, use_sensor_parameter()] = None,
    event_id: Annotated[uuid.UUID | None, use_event_parameter()] = None,
    phases: Annotated[
        list[str] | None,
        Parameter(
            name="phases",
            help=(
                "Names of the phases whose picks are stored. Every other pick,"
                + " unnamed ones included, is ignored. By default every pick is"
                + " stored, and a data source with an unnamed pick is refused."
            ),
            consume_multiple=True,
            negative_iterable=(),
        ),
    ] = None,
    dry_run: Annotated[
        bool,
        Parameter(
            name="dry-run",
            help=(
                "Preview the records that would be added and the initial picks"
                + " that would be new or change time, without modifying the"
                + " database."
            ),
        ),
    ] = False,
    show_progress_bar: Annotated[
        bool,
        Parameter(
            name="progress", help="Display a progress bar while ingesting sources."
        ),
    ] = True,
    _: DebugParameter = DebugParameter(),
) -> None:
    """Add data sources and their initial picks to the AIMBAT project.

    Each data source is processed according to `--type`. For `sac` (the
    default), AIMBAT reads the sensor with its station, the event, the
    seismogram and the initial picks from the file. For types that cannot
    supply a sensor or event, `--use-sensor` and `--use-event` link to
    records already in the project.

    Every data source is read, including those already in the project.
    Records already in the project are reused, and initial picks are
    written by seismogram and phase name, so a time changed in a data
    source replaces the stored one. Nothing is deleted.

    A data source the project cannot represent is refused, and nothing from
    the command is stored. `--dry-run` raises the same refusals.
    """
    from rich.progress import Progress

    from aimbat.actions import add_data

    with Progress(disable=not show_progress_bar) as progress:
        task = progress.add_task("Adding data ...", total=len(data_sources))

        def on_progress(done: int, _total: int) -> None:
            progress.update(task, completed=done)

        result = add_data(
            data_sources,
            data_type,
            sensor_id=sensor_id,
            event_id=event_id,
            phases=phases,
            dry_run=dry_run,
            on_progress=on_progress,
        )

    if dry_run:
        _print_dry_run_results(result)
    for warning in result.warnings:
        print_warning(warning)


@app.command(name="dump")
@handle_issues
def cli_data_dump(
    *,
    dump_parameters: JsonDumpParameters = JsonDumpParameters(),
) -> None:
    """Dump AIMBAT datasources table as a JSON string.

    Output can be piped or redirected for use in external tools or scripts.
    """
    from aimbat.core import dump_data_table

    print_json_dump(dump_data_table, by_alias=dump_parameters.by_alias)


@app.command(name="list")
@handle_issues
def cli_data_list(
    event_id: Annotated[uuid.UUID | Literal["all"], event_parameter_with_all()],
    *,
    table_parameters: TableParameters = TableParameters(),
) -> None:
    """Print a table of data sources registered in the AIMBAT project."""
    from aimbat.core import dump_data_table, resolve_event
    from aimbat.db import engine
    from aimbat.logger import logger
    from aimbat.models import AimbatDataSource, AimbatSeismogram
    from aimbat.models._format import RichColSpec
    from aimbat.utils import uuid_shortener

    from .common import json_to_table

    raw = table_parameters.raw

    with Session(engine) as session:
        logger.debug("Printing data sources table.")

        if event_parameter_is_all(event_id):
            data = dump_data_table(session)
            title = "Data sources for all events"
        else:
            event = resolve_event(session, event_id)
            data = dump_data_table(session, event.id)
            _time = event.time.strftime("%Y-%m-%d %H:%M:%S") if not raw else event.time
            _id = uuid_shortener(session, event) if not raw else event.id
            title = f"Data sources for event {_time} (ID={_id})"

        col_specs = {
            "id": RichColSpec(
                formatter=lambda x: uuid_shortener(
                    session, AimbatDataSource, str_uuid=x
                )
            ),
            "seismogram_id": RichColSpec(
                formatter=lambda x: uuid_shortener(
                    session, AimbatSeismogram, str_uuid=x
                )
            ),
        }

        json_to_table(
            model=AimbatDataSource,
            data=data,
            title=title,
            raw=raw,
            col_specs=col_specs,
        )


def _print_prune_report(
    report: PruneResult, *, will_prune_stations: bool, will_prune_events: bool
) -> None:
    """Print a `PruneResult` as a table plus follow-up warning lines."""
    from pydantic import BaseModel, Field
    from rich.console import Console

    from .common import json_to_table

    console = Console()

    if not report.orphans:
        console.print("No vanished data sources found.")
    else:

        class _OrphanRow(BaseModel):
            source: str = Field(title="Source")
            type: str = Field(title="Type")
            channel: str = Field(title="Channel")
            event: str = Field(title="Event")
            reason: str = Field(title="Reason")

        rows = []
        for orphan in report.orphans:
            rows.append(
                {
                    "source": orphan.sourcename,
                    "type": str(orphan.datatype),
                    "channel": orphan.channel,
                    "event": orphan.event_time.strftime("%Y-%m-%d %H:%M:%S"),
                    "reason": "source file missing",
                }
            )
        json_to_table(rows, model=_OrphanRow, title="Data sources to prune")

    for event_time in report.events_losing_seismograms.values():
        console.print(
            "Event "
            + event_time.strftime("%Y-%m-%d %H:%M:%S")
            + " loses seismograms: its ICCS/MCCC quality may need re-running "
            + "(align / mccc)."
        )

    verb = "removed" if will_prune_stations else "left empty"
    if report.emptied_sensor_ids:
        console.print(f"{len(report.emptied_sensor_ids)} sensor(s) will be {verb}.")
    if report.emptied_station_ids:
        console.print(f"{len(report.emptied_station_ids)} station(s) will be {verb}.")
    if report.emptied_event_ids:
        if will_prune_events:
            console.print(
                f"{len(report.emptied_event_ids)} emptied event(s) will be deleted."
            )
        else:
            console.print(
                f"{len(report.emptied_event_ids)} event(s) will be left with no "
                + "seismograms (pass --prune-empty-events to delete them)."
            )

    if report.total_snapshots:
        print_warning(
            f"{report.total_snapshots} snapshot(s) will be permanently deleted."
        )
    for category, count in report.cascaded_notes.items():
        print_warning(f"{count} {category} note(s) will be deleted.")
    for message in report.warnings:
        print_warning(message)


@app.command(name="prune")
@handle_issues
def cli_data_prune(
    event_id: Annotated[uuid.UUID | Literal["all"], event_parameter_with_all()],
    *,
    dry_run: Annotated[
        bool,
        Parameter(
            name="dry-run",
            help="Show what would be pruned without deleting anything.",
        ),
    ] = False,
    force: Annotated[
        bool,
        Parameter(
            help=(
                "Treat a source whose presence cannot be determined (an "
                + "unreadable file, a missing parent directory, an unreachable "
                + "mount) as vanished instead of stopping."
            ),
        ),
    ] = False,
    prune_empty_stations: Annotated[
        bool,
        Parameter(
            name="prune-empty-stations",
            help="Also delete sensors and stations left with no seismograms.",
        ),
    ] = False,
    prune_empty_events: Annotated[
        bool,
        Parameter(
            name="prune-empty-events",
            help=(
                "Also delete events left with no seismograms. This permanently "
                + "destroys those events' snapshot history."
            ),
        ),
    ] = False,
    confirm: ConfirmParameters = ConfirmParameters(),
) -> None:
    """Delete seismograms whose data source has vanished.

    Reconciles the project with reality after a waveform source is removed (a
    SAC file deleted, a directory moved). Each seismogram whose source can no
    longer be read is deleted, along with its data source, initial picks, and
    processing state and quality in every phase. Frozen snapshot history is
    preserved.

    `prune` never deletes anything the source still provides. To remove a
    seismogram whose data still exist, remove it from the source directory
    first; to exclude one from analysis without deleting it, set `select =
    False` instead.

    Always run with `--dry-run` first: `prune` cannot tell a relocated file
    from a deleted one. Pass `--prune-empty-stations` / `--prune-empty-events`
    to also clean up sensors and stations, or events, left with no
    seismograms.
    """
    from aimbat.actions import prune_data

    def confirm_prune(report: PruneResult) -> bool:
        _print_prune_report(
            report,
            will_prune_stations=prune_empty_stations,
            will_prune_events=prune_empty_events,
        )
        sensors = len(report.emptied_sensor_ids) if prune_empty_stations else 0
        stations = len(report.emptied_station_ids) if prune_empty_stations else 0
        events = len(report.emptied_event_ids) if prune_empty_events else 0
        confirm_or_abort(
            f"Delete {len(report.orphans)} seismogram(s) "
            + f"(+ {sensors} sensor(s), {stations} station(s), {events} event(s), "
            + f"{report.total_snapshots} snapshot(s), {report.total_notes} note(s))?",
            yes=confirm.yes,
        )
        return True

    report = prune_data(
        event_id,
        dry_run=dry_run,
        prune_empty_stations=prune_empty_stations,
        prune_empty_events=prune_empty_events,
        force=force,
        confirm=None if dry_run else confirm_prune,
    )
    # A dry run, or a live run with nothing to prune, never reaches the
    # confirm callback, so the report is still unprinted here.
    if dry_run or not report.orphans:
        _print_prune_report(
            report,
            will_prune_stations=prune_empty_stations,
            will_prune_events=prune_empty_events,
        )


if __name__ == "__main__":
    app()
