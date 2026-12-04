# Adding data

## How AIMBAT stores data

AIMBAT never modifies input files. When a data source is added, AIMBAT reads
what it supplies (sensor and station, event, seismogram and initial picks) and
stores copies in the project database.

A station is identified by its network and station codes, and a sensor by its
station and location code. Each sensor keeps its own location, elevation and
depth, so a borehole sensor and a surface sensor of one station are stored
apart. A seismogram belongs to one sensor and holds its channel code, such as
`BHZ`. The station's own location is nominal: it is taken from the first data
source that names the station. After import, a data source is read for its
waveform samples, read again in full when it is given to `data add` again, and
checked for presence by `data prune`.

`data add` is strict. A data source the project cannot represent is refused with
a message naming it, and nothing from the whole command is stored. The reasons
are listed under [Refused data sources](#refused-data-sources).

!!! warning "Moved or deleted sources"

    AIMBAT stores the path to each data source at import time. A source that is
    later moved, renamed, or deleted can no longer be read. The seismogram stays
    broken until the original path is restored, or until
    [`aimbat data prune`](#pruning-vanished-data-sources) drops it. Data sources are
    best kept in a stable location while a project is in progress.

## Data types

The data type is selected with `--type`:

| Type         | Flag                     | What it provides                                     |
| ------------ | ------------------------ | ---------------------------------------------------- |
| SAC          | `--type sac` *(default)* | Sensor, event, seismogram and initial picks          |
| miniSEED     | `--type mseed`           | Seismogram only                                      |
| JSON event   | `--type json-event`      | Event only                                           |
| JSON station | `--type json-station`    | Sensor with its station only                         |
| JSON picks   | `--type json-picks`      | Initial picks for seismograms already in the project |

The three JSON types use the `.json` extension, so `--type` is what tells them
apart. A miniSEED file carries no sensor or event, so it is added with
`--use-sensor` and `--use-event` (see
[Missing event or station metadata](#missing-event-or-station-metadata)). The
TUI file picker filters by extension, and the CLI reads whatever paths it is
given as the requested type.

See [`aimbat data add`][aimbat._cli.data.cli_data_add] for the full set of
options.

## Adding SAC files

The common case is SAC files in one or more directories, each carrying station
and event headers and initial picks:

=== "CLI"

    ```bash
    aimbat data add *.BHZ
    ```

=== "Shell"

    ```bash
    data add file1.sac file2.sac
    ```

    Glob patterns like `*.sac` are not expanded here: `aimbat shell` has no shell of
    its own to do that. Files are listed explicitly, or added with the CLI at a
    normal prompt.

=== "TUI"

    `i` opens the data type menu, and **SAC** then opens a file picker. The picker
    adds one file at a time and cannot select several files or a directory.

=== "API"

    ```python
    from pathlib import Path

    from aimbat import actions
    from aimbat.io import DataType

    actions.add_data(sorted(Path().glob("*.BHZ")), DataType.SAC)
    ```

Every data source given to `data add` is read, those already in the project
included. Records already in the project are reused, and initial picks are
written by seismogram and phase name, so the same command is safe to re-run. A
pick time changed in a data source replaces the stored one. Nothing is deleted.

`data add` creates no phase and takes no snapshot. A seismogram added to an
event with phases gets default processing parameters in each phase it is a
member of. Phases are added with `aimbat phase add`. See
[Phases and Picks](phases.md).

### Selecting subsets

Standard shell glob patterns apply, at a normal command-line prompt:

=== "CLI"

    ```bash
    aimbat data add event1/*.sac           # one subdirectory
    aimbat data add data/**/*.sac          # recursive (bash 4+ with globstar; zsh)
    aimbat data add data/*/*.BHZ           # vertical component only
    aimbat data add data/II.*.BHZ          # network filter
    ```

=== "Shell"

    Not supported: these all rely on shell glob expansion, which `aimbat shell` has
    no shell of its own to perform. The CLI is used instead, or the matching files
    are listed explicitly.

## Initial picks

An initial pick is the arrival time of one phase on one seismogram, stored with
its phase name. A seismogram has at most one initial pick per phase name. See
[Initial picks](phases.md#initial-picks) for how they are used.

### Picks from SAC files

The picks of a SAC file are its `a` and `t0` to `t9` headers. A pick is named by
the label in its `k` header (`ka`, `kt0`, ...). An unlabelled `a` is P, and an
unlabelled `t` header has no name.

Without `--phases`, every named pick is stored, and a data source with a pick
that has no name is refused, naming the header. `--phases` lists the phase names
to store, and every other pick is ignored, unnamed ones included. `--phases`
takes every name that follows it, so it comes after the data sources:

```bash
aimbat data add *.BHZ --phases P PP
```

No option gives a name to a pick that has none. A pick without a name is
labelled in the data source, or left out with `--phases`.

### Picks from a picks file

A JSON picks file adds initial picks to seismograms already in the project. Each
entry names its seismogram by the codes of its channel and the origin time of
its event. The codes are normalised as pysmo normalises them: surrounding
whitespace is removed, and an empty, blank or `"--"` location code names a
sensor without one. Case is kept. The origin time matches as described in
[How events are matched and de-duplicated](#how-events-are-matched-and-de-duplicated).

```json
[
    {
        "network_code": "IU",
        "station_code": "ANMO",
        "location_code": "00",
        "channel_code": "BHZ",
        "event_time": "2020-01-01T00:00:00Z",
        "phase": "P",
        "time": "2020-01-01T00:06:40.5Z"
    }
]
```

=== "CLI"

    ```bash
    aimbat data add --type json-picks picks.json
    ```

=== "Shell"

    ```bash
    data add --type json-picks picks.json
    ```

=== "TUI"

    `i` opens the data type menu, and **JSON PICKS** then opens a file picker.

=== "API"

    ```python
    from aimbat import actions
    from aimbat.io import DataType

    actions.add_data(["picks.json"], DataType.JSON_PICKS)
    ```

The event of an entry is matched within `event_duplicate_tolerance` (exactly
under `event_duplicate_strict`), as described under
[How events are matched](#how-events-are-matched-and-de-duplicated). A file with
an entry that matches no seismogram, or several, is refused, naming the entry.
`--phases` filters the entries before they are matched. A picks file is not
recorded as a data source, so adding it again writes its picks again.
`--use-sensor` and `--use-event` do not apply to a picks file.

### Conflicting picks

Of two commands, the later one wins. A pick written by one `data add` replaces
the time stored by an earlier one, whichever data type supplied it. Within one
`data add`, conflicting times are refused:

- two data sources that give different times for the same seismogram and phase
    name, naming both;
- one data source that gives two times for one phase name, such as a header
    labelled P and an unlabelled `a`.

Times are compared at the microsecond precision the project stores.

A phase name not in the IASPEI standard phase list is accepted with a warning.

## Refused data sources

Beyond invalid files and the pick rules above, a data source is refused if:

- its channel code is not three upper-case letters or digits, so it has no
    component;
- the project already holds a seismogram of the same event, station and
    component from another data source, whether from the same sensor or another
    one. A stack then never holds two waveforms from one station;
- it is already in the project, linked to another sensor, channel or event (the
    seismogram is deleted and added again instead);
- it has a pick after the end of its seismogram;
- its sensor is placed further from the stored sensor than
    `sensor_coordinate_tolerance` (default {{ sensor_coordinate_tolerance }}),
    horizontally, in elevation or in depth, or has an elevation where the stored
    sensor has none or the other way round. Both data sources are named;
- its event differs in coordinates from the stored event, beyond
    single-precision floating point. Both data sources are named.

A missing depth counts as 0. A sensor placed within
`sensor_coordinate_tolerance` keeps the values of the first data source that
supplied it, and the log records the difference. A sensor that was moved is
expected to have a new location code. Station locations are not compared, since
a station's sensors may lie elsewhere. ICCS and MCCC do not use station or
sensor coordinates.

A sensor is identified by its station and location code only. Two instruments
under one location code, such as a broadband seismometer (`HH?`) and an
accelerometer (`HN?`), or an instrument replaced without a new location code,
are therefore one sensor in the project. For one event only one of them can be
added per component, and their positions are compared as described above.

## How events are matched and de-duplicated

Event matching applies to SAC and `--type json-event` imports alike.

AIMBAT links a newly imported event to an existing one only if its origin time
is **exactly** equal to that event's stored time, to the microsecond (the
precision AIMBAT stores timestamps at), or close to it as described here.

A new origin time that nearly, but not exactly, matches an existing event's time
is not silently turned into a second event. How close counts as "near" is
controlled by `event_duplicate_tolerance` and `event_duplicate_raise_tolerance`
(see [Aimbat Defaults](defaults.md)):

- Within `event_duplicate_tolerance` (default {{ event_duplicate_tolerance }}),
    the existing event is reused, exactly as an exact time match is, and the log
    records both origin times and the gap. A gap this small is usually timestamp
    precision loss upstream, such as the classic v6 SAC header's 32-bit float
    `o` field not round-tripping identically across files, rather than a
    genuinely distinct event.
- Beyond that but within `event_duplicate_raise_tolerance` (default
    {{ event_duplicate_raise_tolerance }}), import is refused, even during
    `--dry-run`. A gap this size usually signals a real timing problem in the
    source data, worth investigating before import.
- Beyond `event_duplicate_raise_tolerance`, the new origin time is treated as a
    genuinely independent event, with no warning.

The check runs against every event AIMBAT already knows about when a file is
processed, including events created earlier in the same `data add` call. Reuse
is always first-wins. The new import links to the existing event's stored time
and location exactly as they are. It never merges, averages, or recomputes from
the new data. In the ambiguous-gap band, `--use-event <ID>` links explicitly to
the existing event and gets past the refusal.

!!! warning "SAC header version 7, or the event provided explicitly"

    Files written with `NVHDR=7` carry a double-precision footer that avoids the
    classic header's rounding issue. Otherwise, the event is supplied once from a
    JSON file and every SAC file linked to it with `--use-event <ID>`, bypassing
    SAC-derived time matching entirely. See
    [Supplying a missing event](#supplying-a-missing-event).

!!! note "Turning near-duplicate detection off"

    `event_duplicate_strict` (see [Aimbat Defaults](defaults.md)) skips both
    tolerance checks, leaving only the exact-time match: any gap of a microsecond or
    more then creates a fully independent event with no warning. It suits only
    source data trusted to be free of timing problems at that precision, such as a
    catalogue known to contain legitimately close but genuinely distinct events in
    an aftershock swarm.

## Previewing before import

`--dry-run` shows what would be added without touching the database, for any
`--type`:

=== "CLI"

    ```bash
    aimbat data add --dry-run *.BHZ
    ```

=== "Shell"

    ```bash
    data add --dry-run file1.sac file2.sac
    ```

=== "API"

    ```python
    from aimbat import actions
    from aimbat.io import DataType

    result = actions.add_data(paths, DataType.SAC, dry_run=True)
    result.sources       # data sources, with flags for new records
    result.pick_changes  # initial picks that would be new or change time
    ```

The TUI has no equivalent, since its file picker imports as soon as a file is
chosen.

The CLI and shell print the stations, sensors, events and seismograms that would
be created, and the initial picks that would be new or change time, each with
the channel of its seismogram. A dry run raises the same refusals as a real run.
A refusal caught by a dry run before a new batch is resolved up front rather
than met by a real import, which stores nothing from the whole command.

## Missing event or station metadata

Some data sources omit event or station metadata, and a miniSEED file carries
neither. The metadata are added from a JSON file first, and the data sources
linked to the resulting record.

The TUI has no equivalent for either, since its file picker cannot link an
import to a pre-existing event or sensor.

### Supplying a missing event

=== "CLI"

    ```bash
    aimbat data add --type json-event event.json
    aimbat data add --use-event <EVENT_ID> *.sac
    ```

=== "Shell"

    ```bash
    data add --type json-event event.json
    data add --use-event <EVENT_ID> file1.sac file2.sac
    ```

=== "API"

    ```python
    from sqlmodel import Session, select
    from aimbat import actions
    from aimbat.db import engine
    from aimbat.io import DataType
    from aimbat.models import AimbatEvent

    actions.add_data([event_json], DataType.JSON_EVENT)
    with Session(engine) as session:
        event_id = session.exec(select(AimbatEvent.id)).one()
    actions.add_data(sac_files, DataType.SAC, event_id=event_id)
    ```

`--use-event` accepts a full UUID or any unique prefix from `aimbat event list`.

### Supplying a missing sensor

A JSON station file adds a sensor with its station. The waveforms are then
linked to that sensor, and only their channel codes are read from them.

=== "CLI"

    ```bash
    aimbat data add --type json-station station.json
    aimbat data add --use-sensor <SENSOR_ID> waveform.sac
    ```

=== "Shell"

    ```bash
    data add --type json-station station.json
    data add --use-sensor <SENSOR_ID> waveform.sac
    ```

=== "API"

    ```python
    from sqlmodel import Session, select
    from aimbat import actions
    from aimbat.db import engine
    from aimbat.io import DataType
    from aimbat.models import AimbatSensor

    actions.add_data([station_json], DataType.JSON_STATION)
    with Session(engine) as session:
        sensor_id = session.exec(select(AimbatSensor.id)).one()
    actions.add_data([waveform_sac], DataType.SAC, sensor_id=sensor_id)
    ```

`--use-sensor` accepts a full UUID or any unique prefix from
`aimbat sensor list`.

### JSON format

A JSON event file matches the structure of
[`AimbatEvent`][aimbat.models.AimbatEvent], and `aimbat event dump` exports
existing records as templates.

**Event:**

```json
{
    "time": "2024-03-15T14:22:11Z",
    "latitude": 37.5,
    "longitude": 143.0,
    "depth": 35000.0
}
```

The depth is in metres.

**Station:** one sensor, with its station nested as in pysmo's
[`Sensor`][pysmo.Sensor] protocol.

```json
{
    "location_code": "00",
    "latitude": 34.9462,
    "longitude": -106.4567,
    "elevation": 1675.0,
    "depth": 145.0,
    "station": {
        "network_code": "IU",
        "station_code": "ANMO",
        "latitude": 34.946,
        "longitude": -106.457,
        "elevation": 1820.0
    }
}
```

The station's elevation is that of the local ground surface. The sensor's
elevation is that of the sensor itself, and its depth is measured below the
local ground surface, both in metres. The sensor's `latitude`, `longitude`,
`elevation` and `depth` are optional, with `latitude` and `longitude` given
together. An omitted latitude and longitude, or elevation, is taken from the
station, and an omitted depth is `null`, so a sensor given without them is at
the station. An omitted `location_code` is empty.

Records are identified by random UUIDs, so JSON exported from one AIMBAT project
imports into another with no risk of ID collisions.

## Checking the import

=== "CLI"

    ```bash
    aimbat data list all          # all data sources in the project
    aimbat event list             # events extracted from imported files
    aimbat station list all       # stations extracted from imported files
    aimbat sensor list all        # sensors extracted from imported files
    aimbat seismogram list <ID>   # the seismograms of one event
    aimbat pick list <ID>         # the initial picks of one event
    ```

=== "Shell"

    ```bash
    data list all
    event list
    station list all
    sensor list all
    seismogram list
    pick list
    ```

=== "TUI"

    The **Project** tab lists events and stations, and the **Live data** tab lists
    the members of the current phase.

=== "API"

    ```python
    from sqlmodel import Session, select
    from aimbat.db import engine
    from aimbat.models import (
        AimbatDataSource,
        AimbatEvent,
        AimbatPick,
        AimbatSeismogram,
        AimbatSensor,
        AimbatStation,
    )

    with Session(engine) as session:
        data_sources = session.exec(select(AimbatDataSource)).all()
        events = session.exec(select(AimbatEvent)).all()
        stations = session.exec(select(AimbatStation)).all()
        sensors = session.exec(select(AimbatSensor)).all()
        seismograms = session.exec(select(AimbatSeismogram)).all()
        picks = session.exec(select(AimbatPick)).all()
    ```

The seismograms of an event outnumber its stations when several components of
one station were added. A seismogram list names the channel and the initial
picks of each seismogram.

## Removing data

The unit of deletion is the **seismogram**, which ties a data source to a sensor
and an event. Deleting a seismogram deletes its data source entry, its initial
picks, and its processing state and quality in every phase. Events, stations and
sensors are shared records, left in place even when no seismogram references
them any more, since they may still be needed or were added deliberately via
JSON. Snapshots keep their frozen copies of a deleted seismogram's processing
state.

=== "CLI"

    ```bash
    aimbat seismogram delete <SEISMOGRAM_ID>   # one seismogram
    aimbat event delete <EVENT_ID>             # an event, its phases and seismograms
    aimbat station delete <STATION_ID>         # a station, its sensors and seismograms
    aimbat sensor delete <SENSOR_ID>           # a sensor and its seismograms
    ```

=== "Shell"

    ```bash
    seismogram delete <SEISMOGRAM_ID>
    event delete <EVENT_ID>
    station delete <STATION_ID>
    sensor delete <SENSOR_ID>
    ```

=== "TUI"

    **Delete seismogram** (`d`) is in the action menu that `Enter` opens on a row of
    the **Live data** tab. Events and stations are deleted the same way from the
    **Project** tab.

=== "API"

    ```python
    from aimbat import actions

    actions.delete_seismograms([seismogram_id])
    actions.delete_events([event_id])
    actions.delete_stations([station_id])
    actions.delete_sensors([sensor_id])
    ```

!!! note "The file on disk is never touched"

    Deleting a seismogram removes the database record and its link to the waveform
    source only. The underlying file is never modified, and the next `data add` of
    it adds the seismogram again.

### Pruning vanished data sources

`aimbat data prune` reconciles a project after a data source disappears, such as
a deleted SAC file or a moved directory. It probes every data source in scope.
Each seismogram whose source can no longer be read is deleted as by
`seismogram delete`. This is the batch, source-driven counterpart to the
single-item `delete` commands.

```bash
aimbat data prune all --dry-run          # preview, deletes nothing
aimbat data prune all                    # prune every event, with a prompt
aimbat data prune <EVENT_ID>             # prune one event only
```

Permanent removal has two parts. First the data source is removed, by deleting
the file or regenerating the source without the seismogram. Then `prune` clears
the leftover record.

`prune` only ever touches sources that have vanished. A source that is still
readable is left alone, and a later `data add` would re-add anything it still
provides. A seismogram that stays in the project but sits out the analysis of a
phase is deselected with `select = False` instead.

!!! warning "Moved is not deleted"

    `prune` cannot tell a relocated file from a deleted one. A `--dry-run` first
    shows what would be removed. If the data still exist elsewhere, restoring the
    path is safer than pruning.

    Sometimes a source's absence cannot be confirmed, for example when its parent
    directory is gone or a mount is unreachable. `prune` then stops rather than
    guessing. `--force` overrides this and treats the source as gone.

!!! tip "What prune leaves behind"

    Removing a member that was in the stack or in the MCCC run leaves the phase's
    ICCS or MCCC quality out of date, so `align` may need re-running afterwards.
    `prune` takes no snapshot.

    Frozen snapshot history is preserved. A snapshot-derived operation such as
    `build_iccs_from_snapshot` or a snapshot plot omits a pruned seismogram.

    By default only seismograms are deleted. `--prune-empty-stations` also removes
    sensors and stations left with nothing, and `--prune-empty-events` events left
    with nothing. `--prune-empty-events` permanently destroys those events' phases
    and snapshots. The dry run and the prompt both report the count.

From the API, [`prune_data`][aimbat.actions.prune_data] returns a `PruneResult`
that describes what was removed, or what a dry run would remove:

```python
from aimbat import actions

result = actions.prune_data("all", dry_run=True)
print(result.orphans)
```
