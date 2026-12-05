# Data and conventions

AIMBAT never changes the input data. After import, a data source such as a SAC or
JSON file is read for its waveform samples, and read again when it is added
again. Everything else lives in a database: event and station metadata, initial
picks, processing parameters, and results.

## The project file

That database is a single [SQLite](https://www.sqlite.org){ target="_blank" }
file, created when a project is initialised. All project state lives in it.
Normal use never requires understanding the schema, but a viewer like
[DB Browser for SQLite](https://sqlitebrowser.org){ target="_blank" } is useful
for inspecting the raw data when something behaves unexpectedly.

![DB Browser](../images/sqlbrowser.png){ loading=lazy }

!!! tip "Keeping the schema up to date"

    AIMBAT occasionally changes the database schema between releases. A
    project whose schema is out of date is refused by every interface until
    `#!bash aimbat db upgrade` is run, and the TUI offers the upgrade at
    startup. This is never automatic, and no data are lost.

## Data hierarchy

A seismogram is a database record linking one data source to a sensor and an
event, and it holds its channel code. A sensor belongs to a station, which may
have several sensors, one per location code. Stations, sensors and events are
shared: many seismograms can reference the same event record. This matters when deleting items, below. An initial pick belongs
to a seismogram, one per phase name.

Processing is organised by phase. A phase is one phase name on one component of
an event, created with `aimbat phase add`. The members of a phase are the seismograms of
its event on its component, and each member has its own processing state in the
phase.

```mermaid
---
title: AIMBAT data hierarchy
---
erDiagram
    EVENT ||--o{ SEISMOGRAM : "used by"
    STATION ||--o{ SEISMOGRAM : "used by"
    SEISMOGRAM ||--|| "DATA SOURCE" : uses
    SEISMOGRAM ||--o{ "INITIAL PICK" : has
    EVENT ||--o{ PHASE : has
    PHASE ||--o{ "MEMBER STATE" : "one per member"
    SEISMOGRAM ||--o{ "MEMBER STATE" : "one per phase"
    PHASE ||--o{ SNAPSHOT : has
```

See [Phases and Picks](../usage/phases.md).

!!! tip "Grouping is by metadata, not by file location"

    Seismograms are grouped into events, stations and sensors solely by
    matching records in the database, so any on-disk layout works. A station is
    matched by its network and station codes, a sensor by its station and
    location code, and an event by its origin time, exactly or within a small
    tolerance. A matched sensor placed further from the stored record than
    `sensor_coordinate_tolerance`, or a matched event whose coordinates differ
    from the stored record, is refused, naming both data sources. See
    [Adding Data](../usage/data.md#refused-data-sources).

A project can hold many events, each with any number of phases. ICCS, MCCC, and
snapshots act on one phase at a time, so the event and phase are selected before
running them. See [Selecting an Event and Phase](../usage/event-selection.md).

## Deleting items

Deletion follows the hierarchy:

- Deleting[^1] an event deletes its phases and its seismograms. Deleting a
  station deletes its sensors and their seismograms, and deleting a sensor
  deletes its seismograms.
- Deleting a seismogram deletes its initial picks and its processing state in
  every phase. It leaves its event, sensor and station in place, even if
  nothing else references them.
- Deleting a phase deletes its processing state and snapshots. The initial
  picks stay.

!!! tip "The logic behind the rules"

    An event, station or sensor can exist without any seismogram, but a
    seismogram cannot exist without an event to record and a sensor to record
    it.

`aimbat data prune` handles a vanished data source, such as a deleted SAC file
or a moved directory. It removes every seismogram whose source can no longer be
read. This is the batch, source-driven counterpart to the single-item `delete`
commands.

Permanent removal has two parts. First the data source is removed, by deleting
the file or regenerating the source without the seismogram. Then
`aimbat data prune` clears the leftover record. A seismogram can also stay in
the project but sit out the analysis of a phase, with `select = False`.

See [Removing data](../usage/data.md#removing-data) for the commands.

## Parameters

Parameters are organised in three tiers:

1. **AIMBAT defaults.** Global settings for application behaviour and the initial
   values of phase and seismogram parameters. Stored outside the project file,
   since some are needed before a project exists. See
   [Aimbat Defaults](../usage/defaults.md).
2. **Phase parameters.** Shared by every member of a phase, such as the time
   window and filter settings. Attributes of
   [`AimbatPhaseParametersBase`][aimbat.models.AimbatPhaseParametersBase].
3. **Seismogram parameters.** Specific to one member of a phase: the refined
   pick and the `select` and `flip` flags. Attributes of
   [`AimbatSeismogramParametersBase`][aimbat.models.AimbatSeismogramParametersBase].

Initial picks are not parameters. They are observations read from the data
sources, and processing starts from them.

!!! tip "There is no save button"

    Parameter changes (a pick, a filter setting, a select flag) are written to
    the database immediately, in every interface. There is no save step and no
    undo. [Snapshots](#snapshots) capture a state to roll back to.

## Snapshots

A snapshot is an independent copy of the parameters of a phase and of the
processing state and quality of its members, taken at any point during
processing. Rolling back restores them exactly and leaves other snapshots
untouched. Adding a phase snapshots it automatically, so its starting state is
always recoverable. Initial picks are not part of a snapshot.

!!! warning "Adding data after a snapshot"

    A snapshot only captures members that exist when it is taken. A seismogram
    added later is not in it, and keeps its current state on a rollback.

See [Snapshots](../usage/snapshots.md) for taking and comparing them.

## UUIDs

Every item in a project is identified internally by a
[UUID](https://en.wikipedia.org/wiki/Universally_unique_identifier):

```text
37a8245f-c508-46a7-9bbc-d1c601e42983
```

Typing these in full is impractical, so AIMBAT displays and accepts truncated
forms, using only as many leading characters as needed to distinguish an item
from others of the same type. Four seismograms with these IDs:

```text
6a4acdf7-6c7b-4523-aaaa-0a674cdc5f2d
647568aa-8361-45ef-bfc8-61f873847f17
c980918d-106d-44d9-a3fa-5740f58edf4e
5dcb5c4b-b416-4a7b-870f-9a8da42a7dd2
```

can be referenced as:

```text
6a
64
c9
5d
```

If two characters are not enough, three are used, and so on.

!!! tip "Identifying an item from its ID"

    `#!bash aimbat utils lookup 6a` lists every event, station, sensor,
    seismogram and snapshot whose ID starts with `6a`, each with a short
    description such as a station's label (`IU.ANMO`). The same characters may belong to items of
    different types, such as a station and a seismogram.

[^1]:
    Deleting items from a project drops them from the database only. AIMBAT
    will _never_ delete or modify any files.
