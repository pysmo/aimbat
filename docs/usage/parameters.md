# Parameters

Processing parameters belong to a phase (the time window, bandpass filter,
minimum CC and the MCCC settings) or to one member of a phase (the refined pick
and the `select` and `flip` flags). All can be changed at any time. They are
part of the [live data](iccs-stack.md#live-data) and are captured by
[snapshots](snapshots.md). Each phase has its own values, so P and pP on the
same seismograms are processed with separate windows, filters and picks.

Any parameter can be set directly through the CLI (`aimbat phase parameter set`,
`aimbat seismogram parameter set`), the shell, the TUI, or the Python API. In
practice the interactive tools below are the usual way, since they show the
effect on the stack or matrix image as a value is chosen.

Changing the time window, bandpass filter, or a pick takes effect immediately:
they change the CC seismograms directly, so the stack and CC values reflect the
new value the next time they are accessed. No ICCS run is needed.

!!! note "Autoflip and autoselect only act during an ICCS run"

    Minimum CC (`min_cc`) changes nothing by itself. It takes effect only through
    autoselect, which, like autoflip, runs only as part of `align iccs`. Lowering
    `min_cc` between runs does not retroactively re-select anything.

## Time window

`window_pre` and `window_post` set how much of the seismogram before and after
the pick enters the cross-correlation. The pick sits at the phase onset, so the
window starts a little before the onset and extends through the arrival. A short
`window_pre` limits how much pre-arrival noise is included. The window should be
narrow enough to be dominated by the target phase rather than noise or later
arrivals.

A window that frames the onset in the stack plot is a reasonable starting point.
Narrowing it once alignment is reasonable often improves precision.

## Bandpass filter

`bandpass_apply`, `bandpass_fmin`, and `bandpass_fmax` control an optional
bandpass filter applied before cross-correlation. On noisy data it can improve
alignment substantially by suppressing frequencies where the signal is weak; the
right band depends on the event, the phase and the array.

Filtering is off by default. When on, the same filter is applied to the
seismograms and the stack, so the cross-correlation always compares like with
like.

!!! tip "Widen the band before narrowing it"

    `bandpass_fmax` must stay above `bandpass_fmin`, and the CLI and TUI set one
    bound at a time. Moving a 0.5-1 Hz band up to 1.5-2 Hz is therefore rejected if
    `bandpass_fmin` goes first. Raise `bandpass_fmax` first and it works; moving the
    band down, lower `bandpass_fmin` first.

## The refined pick

The refined pick (`refined_pick`) is the pick of a member that ICCS refines each
run. Each member has its own, which reflects how far it needs to shift relative
to the stack. A member without a refined pick uses its initial pick. Adjusted
interactively from the stack plot, though, the same shift applies to every
member at once. Interactive picking is therefore a coarse global adjustment,
moving the whole array onto the onset; ICCS does the fine per-member work.

The initial pick is not a parameter and is never changed by processing. See
[Initial picks](phases.md#initial-picks).

## Minimum CC

`min_cc` is the threshold autoselect uses to deselect seismograms. It does not
affect the cross-correlation itself, only which seismograms contribute to the
stack in later iterations.

Set too high early on, it excludes seismograms that would align well once the
stack improves. A permissive starting value, tightened as alignment converges,
works better. `aimbat tool cc` adjusts it interactively.

!!! tip "Window changes shift what min_cc excludes"

    Narrowing the time window typically raises CC values across the array. A
    seismogram that autoselect had deselected can cross back above `min_cc` without
    any real improvement in alignment. Running ICCS with autoselect after narrowing
    the window may call for raising `min_cc`, to deselect it again or keep it
    deselected; see [Autoselect](alignment.md#autoselect).

## Python API

```python
from pandas import Timedelta
from aimbat import actions
from aimbat.types import PhaseParameter, SeismogramParameter

actions.set_phase_parameters(
    phase_id, {PhaseParameter.WINDOW_PRE: Timedelta(seconds=-10)}, validate_iccs=True
)
actions.set_seismogram_parameters(
    phase_id, [seismogram_id], {SeismogramParameter.SELECT: False}
)
```

[`set_phase_parameters`][aimbat.actions.set_phase_parameters] validates the new
values on their own, as one batch, so values that are only valid together are
set together (such as a new `bandpass_fmin` above the old `bandpass_fmax`).
`validate_iccs=True` also checks that they do not break ICCS construction, the
same check the CLI performs. A value ICCS rejects raises `IccsValidationError`
and leaves the parameters unchanged.

## Resetting a seismogram

The parameters of a member (`refined_pick`, `select`, `flip`) can be reset to
their defaults, discarding any refined pick, deselection, or flip. Useful when
one seismogram has drifted too far from the array to be worth correcting by
hand. The member then starts again from its initial pick. Other phases of the
seismogram are not affected.

=== "CLI"

    ```bash
    aimbat seismogram parameter reset <SEISMOGRAM_ID>
    aimbat seismogram parameter reset <SEISMOGRAM_ID> --phase pP
    ```

    `--phase` is needed only when the event of the seismogram has several phases on
    its component.

=== "Shell"

    ```bash
    seismogram parameter reset <SEISMOGRAM_ID>
    ```

=== "TUI"

    Press `Enter` on a row in the **Live data** tab and choose **Reset seismogram**
    (`u`).

=== "API"

    ```python
    from aimbat import actions

    actions.reset_seismogram_parameters(phase_id, [seismogram_id])
    ```

## Interactive adjustment

Four tools set a value by interaction with a waveform plot rather than a typed
number. Each wraps a `pysmo.tools.iccs` function where the exact interaction is
documented: [`update_pick`][pysmo.tools.iccs.update_pick] (`refined_pick`),
[`update_timewindow`][pysmo.tools.iccs.update_timewindow] (`window_pre` /
`window_post`), [`update_min_cc`][pysmo.tools.iccs.update_min_cc] (`min_cc`),
and [`update_bandpass`][pysmo.tools.iccs.update_bandpass] (the filter).

=== "CLI"

    ```bash
    aimbat tool pick --event <ID>     # adjust the picks by clicking on the stack
    aimbat tool window --event <ID>   # set window_pre / window_post by clicking
    aimbat tool cc --event <ID>       # set min_cc by scrolling the matrix image
    aimbat tool bandpass --event <ID> # adjust the bandpass filter interactively
    ```

    `--phase` and `--component` select the phase, as described in
    [Selecting an Event and Phase](event-selection.md#cli-and-shell).

    All four accept `--no-context` and `--all`. `pick`, `window`, and `cc` also
    accept `--causal`; `bandpass` does not take one. Defaults: causal for `pick`,
    zero-phase for `window` and `cc`. See [The ICCS stack](iccs-stack.md) for why
    the defaults differ.

=== "Shell"

    ```bash
    tool pick
    tool window
    tool cc
    tool bandpass
    ```

    All four accept `--no-context` and `--all`. `pick`, `window`, and `cc` also
    accept `--causal`; `bandpass` does not take one. Defaults: causal for `pick`,
    zero-phase for `window` and `cc`. See [The ICCS stack](iccs-stack.md) for why
    the defaults differ.

=== "TUI"

    Press `t` for the **Tools** menu:

    - **Refined pick.** Click in the stack to shift all picks.
    - **Time window.** Click to place the boundaries.
    - **Min CC.** Scroll the matrix image to set the threshold.
    - **Bandpass filter.** Toggle the filter and adjust the bounds.

    Toggle **Context** (`c`) and **All seismograms** (`a`) before launching.
    **Refined pick**, **Time window**, and **Min CC** also show a **zero-phase**
    toggle (`z`); **Bandpass filter** doesn't. The TUI suspends while the matplotlib
    window is open.
