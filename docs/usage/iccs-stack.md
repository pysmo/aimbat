# The ICCS stack

AIMBAT's ICCS instance for a phase is a [`pysmo.tools.iccs.ICCS`][] object. It
holds the current state of every member of the phase that has an initial pick
(picks, select and flip flags) together with the stack and the views derived
from them. Members without an initial pick are not part of it. This page covers
that state and those views. The algorithm that updates them is in
[Aligning with ICCS](alignment.md).

!!! tip "Zero-phase vs causal filtering"

    ICCS always uses the zero-phase filter internally: it introduces no time shift,
    but energy leaking backward in time can smear a sharp onset. A causal filter
    with approximately the same amplitude response avoids that smearing, so it's
    used for viewing purposes, such as picking a phase onset, never by the algorithm
    itself. Which one is shown by default varies per tool, and the default is
    overridable per call (`--causal`, or the TUI's `z` toggle): see
    [Seismogram representations](#seismogram-representations) and
    [Parameters](parameters.md#interactive-adjustment).

## Live data

The live data are the state of the phase currently being worked on. They
comprise the picks, the select and flip flags, and the values derived from them,
as held by the in-memory ICCS instance. The CLI, shell, TUI, and Python API all
read and write this same state, so it always reflects the most recent change,
whichever interface made it. The TUI shows it as a table in its **Live data**
tab.

- **CC values** come from `ICCS.ccs`, a cached property that cross-correlates
    each seismogram against the current stack on first access and clears when
    parameters change. Running `align iccs` is not required to see them: any
    ICCS-consuming command, such as a plot or opening the shell or TUI, computes
    them from whatever picks are currently set.
- **Picks, select, and flip** reflect the database values loaded into the
    instance: the refined pick of each member, or its initial pick while it has
    no refined pick. A change from any interface takes effect immediately, with
    no restart.

Live data are the working set under active adjustment. **Snapshots** are the
frozen checkpoints saved along the way. The TUI polls the database every five
seconds and rebuilds the ICCS instance if an external change (from the CLI or
shell) is detected.

## How the stack is assembled

Each member is windowed around its current pick (its refined pick, or its
initial pick if no refined pick is set yet) and tapered at both ends to suppress
edge effects. These windowed, tapered copies, the **CC seismograms**, are
averaged into the **stack**, using only seismograms with `select = True`.

This does not require running ICCS. The stack, and each seismogram's correlation
with it, are built lazily and cached as soon as the instance exists, from
whatever picks are currently set. Running ICCS then iterates on it: see
[Aligning with ICCS](alignment.md).

## Seismogram representations

Every ICCS instance keeps four representations of each seismogram, all derived
from the original data and never modifying it: **CC** and **context**
seismograms, each with a zero-phase (default) and a causally filtered variant.

- **CC seismograms** are the windowed, tapered copies used in the
    cross-correlation. The window is `window_pre` to `window_post` relative to
    the pick; a cosine taper (width `ramp_width`) just outside the window brings
    the signal smoothly to zero. This is what the algorithm operates on, and
    what is shown with `--no-context`.
- **Context seismograms** are a broader view around the same pick, extended by
    `context_width` on each side, untapered. They exist only for display and
    interactive picking: seeing the waveform beyond the taper edges makes it
    easier to place the window boundaries. This is the default view.
- **Causal variants** exist when a bandpass filter is applied, viewed with
    `--causal`. They are for picking-oriented display only. The algorithm always
    uses the zero-phase CC seismograms.

The time window is highlighted in the plots, so the boundary between the two
representations is always visible.

## Viewing the stack

The stack view overlays all individual seismograms as thin lines over the bold
stack waveform. Lines are coloured by CC on a light-blue-to-pink scale with a
power-law normalisation (γ = 2), which spreads out the high end so that
differences among well-aligned traces are more visible than differences among
poor ones.

=== "CLI"

    ```bash
    aimbat plot stack --event <ID>                 # context mode (default)
    aimbat plot stack --event <ID> --no-context    # CC seismograms only
    aimbat plot stack --event <ID> --all           # include deselected seismograms
    ```

    With `DEFAULT_EVENT_ID` set, `--event` is not needed. `--phase` and
    `--component` select the phase, as described in
    [Selecting an Event and Phase](event-selection.md#cli-and-shell).

=== "Shell"

    ```bash
    plot stack
    plot stack --no-context
    plot stack --all
    ```

=== "TUI"

    Press `t` for the Tools menu and choose **Stack plot**. Toggle **context** and
    **all seismograms** in the menu before launching.

=== "API"

    ```python
    from aimbat import actions
    from aimbat.plot import plot_stack

    bound = actions.prepare_iccs(phase_id)  # also saves the CC values it measures
    plot_stack(bound.iccs, context=True, all_seismograms=False, return_fig=False)
    ```

    `plot_stack` blocks until the window is closed. The instance it plots holds its
    own copy of the waveforms, so nothing needs the database while the window is
    open.

## Viewing the matrix image

The matrix image plots each seismogram as one horizontal row in a 2-D colour
image, time on the x-axis, rows sorted by CC (best-aligned at the top). This
makes systematic misalignment and outlier traces easy to spot.

The same time-window highlight and `context` / `--no-context` toggle apply.

=== "CLI"

    ```bash
    aimbat plot matrix --event <ID>
    aimbat plot matrix --event <ID> --no-context
    aimbat plot matrix --event <ID> --all
    ```

=== "Shell"

    ```bash
    plot matrix
    plot matrix --no-context
    plot matrix --all
    ```

=== "TUI"

    Press `t` and choose **Matrix image**.

=== "API"

    ```python
    from aimbat.plot import plot_matrix_image

    plot_matrix_image(bound.iccs, context=True, all_seismograms=False, return_fig=False)
    ```

## Choosing a view

The two views complement each other:

- **Stack view** shows overall alignment and supports picking a new arrival: the
    stack's shape and its coherence with individual traces are immediately
    apparent.
- **Matrix image** surfaces patterns: a cluster of poor CCs at the bottom, an
    inverted-polarity trace (an opposite-coloured band), or a group of traces
    shifted consistently in one direction.

Using both after a parameter change gives the most complete picture.

## Interactive adjustment

These two plots are also the surface for interactively adjusting the pick, time
window, and minimum CC. During min-CC adjustment the matrix image gains an extra
behaviour: scrolling removes rows from the top, revealing where the well-aligned
seismograms end. See [Parameters](parameters.md) for the tools.

## The `--all` flag

By default the plots show only `select = True` seismograms. `--all` (or the TUI
toggle) adds the deselected ones, useful for checking whether they would recover
under different parameters. Deselected seismograms are still cross-correlated
against the stack and can be re-selected by autoselect; see
[Aligning with ICCS](alignment.md).
