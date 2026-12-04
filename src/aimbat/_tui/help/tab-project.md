# Project tab

The Project tab lists the events and stations in the project. Processing acts on
one phase of one event at a time: one phase name, such as P or SKS, on one
component, such as Z or T. The Live data and Snapshots tabs show nothing until
an event is selected here and it has a phase.

Phases are added from the CLI or the shell
(`aimbat phase add P Z --event <ID>`). Adding a phase takes its first snapshot.
`aimbat data add` creates no phase and takes no snapshot.

**Changes are written to the database immediately.** There is no save step and
no undo. A snapshot (`n` on the Live data tab) records a state to roll back to.

---

## Row action keys and the Enter menu

Every row action below is reachable in two ways:

- **Key.** With a table focused (`Tab` moves the focus between Events and
    Stations), the key of the action runs it. The footer shows the keys of the
    focused table.
- **Menu.** `Enter` on a row opens the same actions as a list.

---

## Contents

### Event bar (top of screen)

The bar above the tabs shows the selected event, its current phase and the ICCS
status of that phase:

- **● ICCS ready**: the members of the phase are loaded in memory and alignment
    can run.
- **○ no ICCS**: no ICCS instance is built. An instance is built in the
    background when an event or phase is selected. A status that persists means
    the instance could not be built, most often because of an invalid parameter
    combination (such as a time window longer than the waveform data), a missing
    data source, or a phase with no member that has an initial pick. `P` opens
    the parameters of the phase. The status updates once the problem is fixed.
- **select a phase (p)**: the event has several phases and none is selected.

### Events table (top)

Lists every event in the project with its origin time, location, depth, and its
numbers of seismograms, stations, phases and snapshots. The selected event is
marked `▶`. The highlighted row drives the quality panel and note on the right.

`s` (or `Enter`, then **Select event**) selects the highlighted event. The
current phase is kept if the event has a phase with the same name and component,
or else its only phase with that name. An event with several phases and no such
phase opens the phase picker.

### Stations table (bottom)

Lists every station with the number of its sensors. Once an event is selected,
stations that did not record it are dimmed.

### Quality panel (right)

Shows the ICCS and MCCC quality metrics of the current phase of the highlighted
event, or of its only phase. For another event with several phases it names the
phases instead. Stations have no statistics. Only values that are valid for the
current parameters are counted.

### Note (below the quality panel)

A Markdown note for the highlighted event or station. **Edit** shows the text
and **View** renders it. A note is saved whenever the editor loses focus or the
View tab is selected.

---

## Row actions: Events

| Key | Action           | Description                                                                                                                                                                                             |
| --- | ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `s` | Select event     | Make this the event to process. Populates the Live data and Snapshots tabs                                                                                                                              |
| `m` | Toggle completed | Mark or unmark a phase of the event as completed. Uses the current phase for the selected event, and the only phase for any other event. Another event with several phases opens the phase picker first |
| `v` | View seismograms | Plot every seismogram of the event, unfiltered, with its initial picks marked                                                                                                                           |
| `d` | Delete event     | Delete the event with its phases, snapshots and seismograms                                                                                                                                             |

## Row actions: Stations

| Key | Action           | Description                                                                                                                                            |
| --- | ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `v` | View seismograms | Plot the seismograms of the station across events on the component of the current phase (every component without one), with their initial picks marked |
| `d` | Delete station   | Delete the station with its sensors and seismograms                                                                                                    |

The plots open in a separate window, and the TUI is suspended until it closes.

---

## Navigation

| Key       | Action                                                |
| --------- | ----------------------------------------------------- |
| `j` / `↓` | Move down                                             |
| `k` / `↑` | Move up                                               |
| `h` / `l` | Scroll left / right (wide tables)                     |
| `g` / `G` | Jump to top / bottom                                  |
| `Enter`   | Open the row action menu                              |
| `Tab`     | Move the focus between the Events and Stations tables |

---

## Global key bindings

| Key       | Action                                                          |
| --------- | --------------------------------------------------------------- |
| `i`       | Add a data source to the project (Project tab only)             |
| `p`       | Select the phase of the selected event                          |
| `P`       | Edit the parameters of the current phase (Events table focused) |
| `r`       | Refresh all panels                                              |
| `c`       | Toggle the light and dark colour themes                         |
| `H` / `L` | Switch tabs                                                     |
| `?`       | Show this help                                                  |
| `q`       | Quit                                                            |
