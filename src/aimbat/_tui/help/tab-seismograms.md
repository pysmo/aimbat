# Live data tab

This tab shows the members of the current phase: the seismograms of the selected
event on the component of the phase. The table is empty until an event is
selected on the **Project** tab (`s` on an event row) and a phase is selected
(`p`).

**Every change here is written to the database immediately.** Row actions
(toggle select, toggle flip, reset, delete) take effect at once, with no save
step.

---

## Contents

Each row is one member of the phase. A seismogram that is a member of several
phases, such as P and pP on Z, has a separate state in each. Rows are sorted by
Stack CC, highest first, with members without a Stack CC last and ties sorted by
channel. Members that are not selected are faded. The columns are:

| Column          | Description                                                                                                     |
| --------------- | --------------------------------------------------------------------------------------------------------------- |
| ID              | Shortened ID of the seismogram                                                                                  |
| Name            | Station network and name                                                                                        |
| Channel         | Channel code                                                                                                    |
| Initial pick    | The initial pick of the seismogram for this phase, read from its data source. Empty for a member without one    |
| Select          | `✓` if the member is included in the ICCS stack. Empty for a member without an initial pick                     |
| Flip            | Marked if the polarity of the member is inverted (multiplied by −1). Empty for a member without an initial pick |
| Δt (s)          | Refined pick minus initial pick, in seconds. Empty until a refined pick is set                                  |
| MCCC err Δt (s) | Timing uncertainty from the last MCCC run                                                                       |
| MCCC refused    | Whether the last MCCC run left the pick unrefined                                                               |
| Stack CC        | Correlation coefficient with the current ICCS stack                                                             |
| MCCC CC         | Mean cross-correlation coefficient in the MCCC run                                                              |
| MCCC CC std     | Standard deviation of the cross-correlation coefficients in the MCCC run                                        |

Quality columns show only values that are valid for the current parameters and
picks. MCCC columns are empty until MCCC has run.

### Members without an initial pick

A member without an initial pick is listed but not processed: ICCS and MCCC
leave it out, it has no Stack CC, and its plot is empty. Its row is faded and
sorted with the members without a Stack CC, and select and flip are refused for
it. It is processed once a data source supplies the pick (`aimbat data add`,
from the data source or a picks file). Alignment is refused for a phase with no
member that has an initial pick.

### The ICCS stack

ICCS (Iterative Cross-Correlation and Stack) cross-correlates each selected
member against the stack, adjusts the refined picks, rebuilds the stack, and
repeats until it converges. Only members with `Select = ✓` contribute to the
stack. A member without a refined pick starts from its initial pick.

Stack CC is computed whenever the ICCS instance is built, which happens when the
phase is selected and after a parameter change, so it is available before any
alignment. An ICCS run (`a`) updates the refined picks and Stack CC.

### Seismogram plot (right panel)

The right panel shows the highlighted member in two tabs:

- **CC**: the cross-correlation seismogram, tapered and normalised in the time
    window. This is what ICCS correlates with the stack.
- **Context**: the same seismogram with extra waveform beyond the time window,
    for judging the window boundaries.

The x-axis is time in seconds relative to the refined pick, or to the initial
pick while no refined pick is set. Amplitudes are normalised.

### Note (right panel)

A Markdown note for the highlighted seismogram. **Edit** shows the text and
**View** renders it. A note is saved whenever the editor loses focus or the View
tab is selected. The note belongs to the seismogram, not to the phase.

### Typical sequence

1. Select an event on the Project tab, and a phase with `p`.
2. Look for outliers (very low Stack CC) and reversed polarity.
3. Run ICCS (`a`, then **ICCS**).
4. Adjust the picks or the time window with the interactive tools (`t`) where
    needed.
5. Exclude clear outliers with **Toggle select** (`s` on the row).
6. Take a snapshot (`n`).
7. Run MCCC (`a`, then **MCCC**) for the final picks.

---

## Row actions

Each key runs its action while this table is focused. `Enter` opens the same
actions as a menu.

| Key | Action            | Description                                                                                                              |
| --- | ----------------- | ------------------------------------------------------------------------------------------------------------------------ |
| `s` | Toggle select     | Include or exclude the member from the ICCS stack                                                                        |
| `f` | Toggle flip       | Invert the polarity of the member                                                                                        |
| `u` | Reset seismogram  | Reset the refined pick, select and flip of the member to their defaults. Other phases of the seismogram are not affected |
| `d` | Delete seismogram | Delete the seismogram from the project, with its initial picks and its state in every phase                              |

---

## Navigation

| Key       | Action                            |
| --------- | --------------------------------- |
| `j` / `↓` | Move down                         |
| `k` / `↑` | Move up                           |
| `h` / `l` | Scroll left / right (wide tables) |
| `g` / `G` | Jump to top / bottom              |
| `Enter`   | Open the row action menu          |

---

## Global key bindings

| Key       | Action                                   |
| --------- | ---------------------------------------- |
| `a`       | Run alignment (ICCS or MCCC menu)        |
| `t`       | Open the interactive tools               |
| `p`       | Select the phase of the selected event   |
| `P`       | Edit the parameters of the current phase |
| `n`       | Create a snapshot of the current phase   |
| `r`       | Refresh all panels                       |
| `c`       | Toggle the light and dark colour themes  |
| `H` / `L` | Switch tabs                              |
| `?`       | Show this help                           |
| `q`       | Quit                                     |

In the tools menu (`t`), `c` toggles the context waveforms and `a` includes all
members, for every tool. `z` switches **Refined pick**, **Time window** and
**Min CC** between zero-phase and causal filtering. In the alignment menu (`a`),
`f` toggles autoflip and `s` autoselect for ICCS, and `a` includes all members
for MCCC.
