# Using AIMBAT

AIMBAT has four interfaces: the command line, an interactive shell, a terminal
UI, and a Python API. All four read and write the same project database, so a
change made in one is immediately visible to the others. There is no
synchronisation step.

## The four interfaces

### Command line

```bash
aimbat <command> [options]
```

One operation per invocation: it runs, prints its result, and exits non-zero on
error. Commands are grouped (`data`, `event`, `align`, ...), and `--help` works
at every level. Commands and options can be completed with **Tab** once
[tab completion](../first-steps/installation.md#tab-completion) is installed.

A full CLI session:

```bash
aimbat project create
aimbat data add *.BHZ
aimbat event list                # the event ID
export DEFAULT_EVENT_ID=6a4a
aimbat phase add P Z
aimbat align iccs --autoflip --autoselect
aimbat snapshot create "post-ICCS"
aimbat align mccc
aimbat snapshot create "post-MCCC"
```

With one phase, the commands need no `--phase`. See
[Selecting an Event and Phase](event-selection.md).

Chaining calls like this in a shell script works for a simple, fixed sequence.
For anything with branching, loops, or error handling, use the
[Python API](#python-api) instead.

### Interactive shell

```bash
aimbat shell
```

Wraps the same commands without the leading `aimbat`, and keeps an event and
phase context so `--event` and `--phase` need not be repeated. Keeping the
session open avoids the per-command startup cost, and tab completion doubles as
command discovery.

```
aimbat> event switch 6a4a
aimbat [6a4a]> phase switch pP
aimbat [6a4a pP]> align iccs
```

**Tab** also completes fixed values such as parameter names, the IDs of events,
stations, seismograms, initial picks and snapshots from the project, and the
phase names and components of `--phase`, `--component`, `phase add` and
`phase switch`. Each ID is listed with a short description, such as an event's
time or a seismogram's station. With an event selected, only that event's
seismograms, initial picks and snapshots are offered. Phase names and components
follow the event given on the line, or else the selected one. Completion from
the project is available only in the shell, not on the command line.

After each command the shell reports whether the ICCS instance of the current
phase is still valid, and rejects a parameter change that would invalidate it
before it reaches the database. Exit with `exit`, `quit`, `q`, or **Ctrl+D**.

### Terminal UI

```bash
aimbat tui
```

Where most processing happens once data have been added. A full-screen,
keyboard-driven interface over three tabs:

- **Project.** Events and stations; select the event to work on here.
- **Live data.** The members of the current phase of the selected event.
- **Snapshots.** Saved snapshots of the current phase.

Each row has its own actions, shown as footer shortcuts when the row has focus,
or via `Enter`. Press `?` for the full, context-aware key bindings.

### Python API

For anything beyond a short, fixed sequence of commands, this is more robust
than scripting the CLI: real control flow and error handling, instead of gluing
shell commands together. Paired with a modern IDE, it provides a pleasant
development experience (e.g. auto-completion). Mixing it with the CLI, shell, or
TUI on the same project is fine; all four read and write the same database.

A full API session, mirroring the CLI one above:

```python
from pathlib import Path

from sqlmodel import Session, select
from aimbat import actions
from aimbat.core import create_project
from aimbat.db import engine
from aimbat.io import DataType
from aimbat.models import AimbatEvent

create_project(engine)
actions.add_data(sorted(Path().glob("*.BHZ")), DataType.SAC)

with Session(engine) as session:
    event_id = session.exec(select(AimbatEvent.id)).first()

phase_id = actions.add_phase(event_id, "P", "Z")
actions.run_iccs(phase_id, autoflip=True, autoselect=True)
actions.create_snapshot(phase_id, comment="post-ICCS")
actions.run_mccc(phase_id)
actions.create_snapshot(phase_id, comment="post-MCCC")
```

!!! tip "Actions and sessions"

    Each function in [`aimbat.actions`][aimbat.actions] is one complete user action,
    saved to the project when it returns, as a CLI command is. Reading from the
    database needs a `Session`: a SQLAlchemy object that tracks changes against the
    project database until they are committed, opened as a context manager so it
    always closes cleanly. The building blocks in [`aimbat.core`][aimbat.core] take
    a session and never commit: nothing they change is saved until
    `session.commit()`.

See each chapter's API tab or "Python API" section for the calls behind that
chapter's workflow, and [Recipes](recipes.md) for API fundamentals and
cross-cutting scripts.

## Choosing an event and phase

A project can hold many events, each with several phases, but processing acts on
one phase at a time, so it needs to be selected before running ICCS, MCCC, or
taking a snapshot. The CLI and shell track this selection separately from the
TUI. The Python API has no such state, and every call takes the phase
explicitly. See [Selecting an Event and Phase](event-selection.md).

## Live data and saving

The parameters of the selected phase and the processing state of its members are
the **live data**, which every interface reads and writes. Changes are written
to the database immediately. There is no save step and no undo. See
[Snapshots](snapshots.md) to capture a state to roll back to, and
[The ICCS Stack](iccs-stack.md#live-data) for what the live data includes.

## Record IDs

Events, stations, seismograms and snapshots are identified by ID. Tables show a
shortened form, and commands accept either the full ID or any prefix that is
unique among records of the required type. `aimbat utils lookup` lists the
records an ID belongs to:

```bash
aimbat utils lookup 5e
```

Each match is shown with a short description, such as an event's time or a
station's network and name. A shortened ID is unique only among records of the
same type, so it may match records of several types.

## Notes

Every event, station, seismogram, and snapshot can carry a freeform Markdown
note, for recording observations or decisions.

=== "CLI"

    ```bash
    aimbat event note read <ID>
    aimbat event note edit <ID>  # opens $EDITOR, saves on exit
    ```

    Same pattern for `station`, `seismogram`, and `snapshot`. With no note yet,
    `read` prints `(no note)` and `edit` opens an empty buffer; the note saves when
    the editor closes without error.

=== "Shell"

    ```bash
    event note read <ID>
    event note edit <ID>
    ```

    Same "no note yet" behaviour as the CLI.

=== "TUI"

    The **Note** panel next to a table shows the highlighted row's note, with
    **View** and **Edit** tabs (moving the cursor to a row is enough; `Enter` opens
    the row's action menu instead). An edit saves automatically when the Edit tab
    loses focus or the View tab is selected. With no note yet, the View tab shows a
    placeholder instead.

=== "API"

    ```python
    from sqlmodel import Session
    from aimbat.db import engine
    from aimbat.core import get_note_content, save_note

    with Session(engine) as session:
        content = get_note_content(session, "event", event_id)
        save_note(session, "event", event_id, "some note text")
        session.commit()
    ```

    `target` is one of `event`, `station`, `seismogram`, `snapshot`. With no note
    yet, `get_note_content` returns an empty string.

## What every interface enforces

- **Validation.** A parameter change that would produce an invalid
    configuration, such as a time window extending past a seismogram's data, is
    rejected, and the live data are left unchanged.
- **Schema currency.** A project whose schema predates the installed AIMBAT
    version is refused until it is upgraded, for the CLI, shell, TUI and code
    that imports `aimbat.db.engine` directly. A project from before the current
    project format cannot be upgraded at all. See [Project](project.md).
- **External changes.** The TUI polls the database every five seconds and picks
    up changes made from the CLI or shell.

Logging is controlled by `AIMBAT_LOG_LEVEL` and `AIMBAT_LOGFILE`, or `--debug`
for one invocation. See [Aimbat Defaults](defaults.md).

!!! warning "Unexpected warnings"

    A warning before any parameter has been changed usually means something is wrong
    with the data themselves, for example a seismogram with incomplete data.
