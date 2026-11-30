# Phases and picks

The seismograms of an event are processed one phase at a time. A phase is one
phase name on one component of an event, such as P on Z or SKS on T. It is the
unit of processing. The processing parameters, quality metrics, snapshots and
completed flag all belong to a phase.

## Components and members

The component of a seismogram is the last character of its channel code. The
members of a phase are the seismograms of its event on its component. Members
are never assigned by hand. A seismogram added to an event later becomes a
member of every phase of that event on its component.

Each member has its own refined pick and its own `select` and `flip` flags in
each of its phases. A seismogram can therefore be a member of several phases,
such as P and pP on Z, with a separate state in each.

## Initial picks

An initial pick is the arrival time of one phase on one seismogram, as read from
a data source. It is an observation, not a result of processing. A seismogram
has at most one initial pick per phase name. The initial pick of a member is the
initial pick of its seismogram with the name of the phase.

ICCS starts from the initial pick of each member until it has a refined pick. A
member without an initial pick is listed with the other members but is left out
of ICCS and MCCC until a data source supplies the pick. `align` and MCCC refuse
a phase with no member that has an initial pick.

Initial picks enter a project only through `data add`, from the data source
itself or from a picks file. See [Initial picks](data.md#initial-picks).

=== "CLI"

    ```bash
    aimbat pick list <ID>            # the initial picks of one event
    aimbat pick list all             # every event
    aimbat pick list <ID> --summary  # counts per phase name and component
    aimbat pick delete <PICK_ID>
    ```

=== "Shell"

    ```bash
    pick list
    pick list all
    pick list --summary
    pick delete <PICK_ID>
    ```

=== "TUI"

    The **Picks** column of the seismogram table names the initial picks of each
    seismogram. Picks are deleted from the CLI, shell or API.

=== "API"

    ```python
    from sqlmodel import Session
    from aimbat import actions
    from aimbat.core import dump_pick_summary, dump_pick_table
    from aimbat.db import engine

    with Session(engine) as session:
        picks = dump_pick_table(session, event_id=event_id)
        summary = dump_pick_summary(session, event_id=event_id)

    actions.delete_picks([pick_id])
    ```

The summary has one row per phase name and component found among the initial
picks of an event. Each row gives the number of the event's seismograms on that
component with a pick of that name, and the number of the event's seismograms on
that component. It reports what the data sources supplied and does not judge
which phases to add.

Deleting an initial pick leaves the processing state of the seismogram in its
phases as it is. The next `data add` of the data source writes the pick again,
so a wrong pick is corrected in its data source, or by adding a picks file with
the correct time.

## Adding a phase

A phase is created explicitly, never by an import:

=== "CLI"

    ```bash
    aimbat phase add P Z --event <ID>
    aimbat phase add SKS T --event <ID>
    ```

=== "Shell"

    ```bash
    phase add P Z
    ```

=== "TUI"

    The TUI has no command to add a phase. A phase added from the CLI, shell or API
    appears on the next refresh.

=== "API"

    ```python
    from aimbat import actions

    phase_id = actions.add_phase(event_id, "P", "Z")
    ```

Each member gets default processing parameters, and an automatic snapshot of the
new phase is taken. An event with no seismogram on the component is refused. A
name that is not in the IASPEI standard phase list is accepted with a warning.

## Listing phases

=== "CLI"

    ```bash
    aimbat phase list <ID>  # the phases of one event
    aimbat phase list all   # every event
    ```

=== "Shell"

    ```bash
    phase list
    phase list all
    ```

=== "TUI"

    Pressing `p` opens the phase picker for the selected event. See
    [Selecting an Event and Phase](event-selection.md#tui).

=== "API"

    ```python
    from sqlmodel import Session
    from aimbat.core import get_phases
    from aimbat.db import engine

    with Session(engine) as session:
        phases = get_phases(session, event_id)
    ```

The table shows each phase with its number of members, how many of them have an
initial pick, its snapshots, and whether it is marked as completed.

## Marking a phase as completed

The completed flag records that the work on a phase is finished. It is
bookkeeping only and does not affect processing.

=== "CLI"

    ```bash
    aimbat phase completed --event <ID> --phase P
    ```

=== "Shell"

    ```bash
    phase completed --phase P
    ```

=== "TUI"

    Pressing `m` on a row of the **Events** table in the **Project** tab toggles the
    flag of the current phase for the selected event, and of the only phase for any
    other event. Another event with several phases opens the phase picker first.

=== "API"

    ```python
    from aimbat import actions

    completed = actions.toggle_phase_completed(phase_id)
    ```

## Deleting a phase

Deleting a phase deletes its parameters, the processing state and quality of its
members, and its snapshots. The initial picks stay, since they are observations
of the seismograms rather than part of the phase.

=== "CLI"

    ```bash
    aimbat phase delete --event <ID> --phase pP
    ```

=== "Shell"

    ```bash
    phase delete --phase pP
    ```

=== "API"

    ```python
    from aimbat import actions

    actions.delete_phases([phase_id])
    ```
