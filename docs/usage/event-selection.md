# Selecting an event and phase

Processing commands act on one phase of one event at a time. After import and
[adding a phase](phases.md#adding-a-phase), the next step is selecting the event
and phase to inspect or align.

## Listing events

=== "CLI"

    ```bash
    aimbat event list
    ```

=== "Shell"

    ```bash
    event list
    ```

=== "TUI"

    The **Project** tab, under **Events**.

=== "API"

    ```python
    from sqlmodel import Session, select
    from aimbat.db import engine
    from aimbat.models import AimbatEvent

    with Session(engine) as session:
        events = session.exec(select(AimbatEvent)).all()
    ```

The CLI and TUI tables show each event's ID, origin time, location and number of
phases, with IDs truncated to the shortest prefix that other commands still
accept unambiguously. The API returns full model objects with untruncated IDs.
The phases of an event are listed with `aimbat phase list`. See
[Listing phases](phases.md#listing-phases).

## CLI and shell

The event is given as a full UUID or any unique prefix, either as the first
positional argument or with `--event` (`--event-id` is an equivalent):

```bash
aimbat align iccs 6a4a
aimbat snapshot create --event 6a4a
```

The phase is given with `--phase` and `--component`:

```bash
aimbat align iccs 6a4a --phase P --component Z
```

Either may be omitted when the other selects one phase of the event, and both
when the event has only one phase. `--phase P` alone is enough for an event
whose only P phase is on Z, and `--component T` alone for an event with one
phase on T.

For a run of commands on the same event and phase, the environment variables
`DEFAULT_EVENT_ID`, `DEFAULT_PHASE` and `DEFAULT_COMPONENT` avoid repeating
them. They are used whenever the corresponding option is not given:

```bash
export DEFAULT_EVENT_ID=6a4a
export DEFAULT_PHASE=P
aimbat align iccs
aimbat snapshot create "post-ICCS"
```

`DEFAULT_COMPONENT` applies when no phase name is given, or when the name is the
one in `DEFAULT_PHASE`. A different name given with `--phase` does not take it.
`unset` clears a variable, and an empty value counts as unset. In the shell,
`event switch <ID>` sets the event for the session, and
`phase switch <NAME> [COMPONENT]` sets the phase. Both show in the prompt and
are cleared when given no argument. The phase is kept across `event switch`, so
the same phase is selected on each event. `--event`, `--phase` and `--component`
on a command take precedence.

!!! note "Not AIMBAT settings"

    `DEFAULT_EVENT_ID`, `DEFAULT_PHASE` and `DEFAULT_COMPONENT` are plain shell
    environment variables read by the CLI argument parser. They have no `AIMBAT_`
    prefix, cannot be set in `.env`, and do not appear in `aimbat utils settings`.

## TUI

The TUI keeps its own selection, independent of the CLI and shell.

Pressing `s` on a row in the **Project** tab's **Events** table (or `Enter`,
then **Select event**) selects that event. The current phase is kept if the
event has a phase with the same name and component. Otherwise the event's only
phase with that name is selected, or its only phase. An event with several
phases and none of them selected this way opens the phase picker.

Pressing `p` opens the phase picker for the selected event at any time. The
event and phase show in the bar at the top of the screen, and populate the
**Live data** and **Snapshots** tabs.

## Python API

Functions in [`aimbat.actions`][aimbat.actions] that act on a phase take its ID,
and the functions in [`aimbat.core`][aimbat.core] take the phase or its ID.
There is no equivalent of `DEFAULT_EVENT_ID` or `DEFAULT_PHASE`.
[`resolve_phase`][aimbat.core.resolve_phase] finds a phase of an event by name
and component, under the same rules as `--phase` and `--component`:

```python
from sqlmodel import Session, select
from aimbat.core import resolve_phase
from aimbat.db import engine
from aimbat.models import AimbatEvent

with Session(engine) as session:
    event = session.exec(select(AimbatEvent)).first()
    phase = resolve_phase(session, event.id, name="P")
    phase_id = phase.id
```
