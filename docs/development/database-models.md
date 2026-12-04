# Database models

A project is a single SQLite database. Its tables are defined as SQLModel
classes in [`aimbat.models`][aimbat.models], where each column is documented.
This page describes how the tables relate to one another. All primary keys are
UUIDs.

The models hold three kinds of record. Observations come from the data sources:
events, stations, sensors, seismograms and their initial picks. A phase is a
processing decision, created explicitly and never by an import. Processing state
belongs to a phase. It consists of the parameters and quality of the phase, and
the parameters and quality of each of its members.

## Observations

```mermaid
erDiagram
    AimbatStation ||--o{ AimbatSensor : "has"
    AimbatSensor ||--o{ AimbatSeismogram : "records"
    AimbatEvent ||--o{ AimbatSeismogram : "has"
    AimbatSeismogram ||--|| AimbatDataSource : "read from"
    AimbatSeismogram ||--o{ AimbatPick : "has"
```

- An event is identified by its origin time, which is unique within a project.
- A station is unique on `(network_code, station_code)` and satisfies pysmo's
    [`Station`][pysmo.Station] protocol. Its location is nominal, taken from the
    first data source that names it.
- A sensor is unique on `(station_id, location_code)` and satisfies pysmo's
    [`Sensor`][pysmo.Sensor] protocol. It holds its own location, elevation and
    depth.
- A channel is not a table. A seismogram holds its `channel_code`, and its
    component is the last character of that code.
- A seismogram belongs to exactly one event and one sensor, unique on
    `(sensor_id, event_id, channel_code)`. Its event, sensor and channel never
    change. A project holds at most one seismogram per event, station and
    component, which import enforces.
- `AimbatDataSource` records where the waveform of a seismogram is stored and in
    which format. A data source is used by one seismogram only.
- `AimbatPick` is an initial pick: a time with a phase name, unique on
    `(seismogram_id, phase_name)`. It is written by `data add` and has no
    provenance.

## Phases

```mermaid
erDiagram
    AimbatEvent ||--o{ AimbatPhase : "has"
    AimbatPhase ||--|| AimbatPhaseParameters : "has"
    AimbatPhase ||--o| AimbatPhaseQuality : "has"
    AimbatPhase ||--o{ AimbatSeismogramParameters : "one per member"
    AimbatSeismogram ||--o{ AimbatSeismogramParameters : "one per phase"
    AimbatSeismogramParameters ||--o| AimbatSeismogramQuality : "has"
```

- `AimbatPhase` is one phase name on one component of an event, unique on
    `(event_id, name, component)`.
- The members of a phase are the seismograms of its event on its component.
    Membership is derived, not stored, but each member has one
    `AimbatSeismogramParameters` row in the phase, unique on
    `(phase_id, seismogram_id)`. One function creates these rows, on `phase add`
    and on import of a new seismogram, so they exist for every member and for no
    other seismogram.
- The initial pick of a member is found by key: the pick of its seismogram with
    the name of the phase. No row refers to a pick. A member may have none.
- The phase parameters (`AimbatPhaseParameters`) are one-to-one with the phase,
    and hold its `completed` flag. The seismogram parameter `refined_pick` is
    the refined pick of a member. While it is empty, the initial pick is used in
    its place.
- A seismogram quality row hangs off the seismogram parameters, one-to-one
    through `seismogram_parameters_id`, and is created when an ICCS instance is
    first built for the phase. A phase quality row is created when MCCC results
    are first stored, either by an MCCC run or by rolling back to a snapshot.
- Quality rows store `iccs_fingerprint` and `mccc_fingerprint`, digests of the
    inputs the values were computed from, and `mccc_members`, the members that
    took part in the MCCC run. `mccc_refused` records the members whose pick
    MCCC left unrefined. A stored value is reported only while its fingerprint
    matches the current inputs, and the MCCC results of a member only if it took
    part in the run. See [Quality validity](quality-validity.md).

The meaning of each parameter is described in
[Parameters](../usage/parameters.md).

!!! warning "Reading quality values directly"

    The quality columns hold the last computed values, including values that no
    longer apply. A query that reads them directly therefore also returns
    out-of-date values. [`Validity`][aimbat.core.Validity] determines which stored
    values still match the current inputs (see the
    [Quality analysis recipe](../usage/recipes/quality-analysis.md)).

### Base, live and snapshot classes

Each of the four kinds of row (phase parameters, seismogram parameters, phase
quality and seismogram quality) is defined by three classes. A base class
declares the fields, and a live table and a snapshot table both inherit from it.
For phase parameters, these are `AimbatPhaseParametersBase`,
`AimbatPhaseParameters` and `AimbatPhaseParametersSnapshot`.

A field added to a base class therefore appears in both the live table and the
snapshot table. The fingerprint columns are declared on the quality base
classes, so snapshots store them too.

## Snapshots

```mermaid
erDiagram
    direction LR
    AimbatPhase ||--o{ AimbatSnapshot : "has"
    AimbatSnapshot ||--|| AimbatPhaseParametersSnapshot : "has"
    AimbatSnapshot ||--o{ AimbatSeismogramParametersSnapshot : "has"
    AimbatSnapshot ||--o| AimbatPhaseQualitySnapshot : "has"
    AimbatSnapshot ||--o{ AimbatSeismogramQualitySnapshot : "has"
```

- A snapshot numbers itself within its phase by `sequence`, in the order the
    snapshots were taken. The pair `(phase_id, sequence)` is unique.
- A snapshot freezes only the quality that is valid when it is taken, with its
    fingerprints.
- Initial picks are not frozen: they are observations, and a snapshot records
    processing state.
- A frozen copy is matched to its live record by the snapshot's phase and, for
    seismogram parameters and quality, by its `seismogram_id`. That column has
    no foreign key, so deleting a seismogram leaves earlier snapshots intact.
- Deleting a snapshot removes its rows and its note.

## Deletes

Deletes cascade down the ownership tree:

- Deleting an event removes its seismograms, phases, snapshots and notes.
- Deleting a station removes its sensors and their seismograms.
- Deleting a sensor removes its seismograms. Its station stays.
- Deleting a seismogram removes its data source, initial picks, its parameters
    and quality in every phase, and its note. Frozen snapshot copies stay.
- Deleting a phase removes its parameters, quality, the parameters and quality
    of its members, and its snapshots. The initial picks stay.

## Notes

```mermaid
erDiagram
    AimbatEvent      |o--o| AimbatNote : "annotated by"
    AimbatStation    |o--o| AimbatNote : "annotated by"
    AimbatSeismogram |o--o| AimbatNote : "annotated by"
    AimbatSnapshot   |o--o| AimbatNote : "annotated by"
```

A note belongs to exactly one event, station, seismogram or snapshot, which a
`CHECK` constraint enforces. A partial unique index on each foreign key limits
each record to one note. A note is deleted together with the record it belongs
to.

## Writes

A table model skips validation in its constructor, so every record written in
`src` is built with `model_validate`. A test over the source tree fails on a
direct call of a table-model constructor.
