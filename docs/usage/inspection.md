# Initial data inspection

Before aligning anything, a visual check of the imported seismograms catches
obvious problems: garbled waveforms, excessive noise, flat traces, data gaps.
Catching these early avoids tuning parameters around unusable data.

This pass is for the obvious cases only. Autoselect handles borderline traces
algorithmically, across the whole array, not one trace at a time.

Two views help.

## By event

A record section: every seismogram for one event, sorted by epicentral distance,
with absolute time on the x-axis. Coherent arrivals show as a roughly linear
moveout across the traces. A short vertical line on each trace marks each of its
initial picks. The view covers every seismogram of the event, on every
component, and does not depend on a phase.

=== "CLI"

    ```bash
    aimbat plot seismograms <ID>
    ```

=== "Shell"

    ```bash
    plot seismograms <ID>
    ```

=== "TUI"

    In the **Project** tab, press `Enter` on an event row and choose **View
    seismograms**.

=== "API"

    ```python
    from sqlmodel import Session
    from aimbat.db import engine
    from aimbat.models import AimbatEvent
    from aimbat.plot import plot_seismograms, show_figure

    with Session(engine) as session:
        event = session.get(AimbatEvent, event_id)
        fig, _ = plot_seismograms(event, return_fig=True)

    show_figure(fig)
    ```

    Building the figure reads the event from the database, so it happens inside the
    session; showing it blocks until the window is closed, so it happens outside.

With many traces, only a subset shows at first. Scrolling pans through the rest;
scrolling with **Shift** held pans the time axis.

Look for:

- traces that are flat, clipped, or incoherent with the array
- stations with excessive noise relative to signal
- arrivals much earlier or later than moveout predicts
- unusually large or small amplitudes after normalisation, often a gain problem
    in the original file

## By station

Every seismogram recorded at one station across all events in the project,
stacked vertically in order of event time, with time since the event origin on
the x-axis. The initial picks are marked as in the event view. Useful for
telling whether a station is consistently problematic or the issue is isolated
to one event. `--component` limits the plot to one component, and defaults to
`DEFAULT_COMPONENT` where that is set.

=== "CLI"

    ```bash
    aimbat station plotseis <STATION_ID> --component Z
    ```

=== "Shell"

    ```bash
    station plotseis <STATION_ID> --component Z
    ```

=== "TUI"

    In the **Project** tab, press `Enter` on a station row and choose **View
    seismograms**.

=== "API"

    ```python
    from sqlmodel import Session
    from aimbat.db import engine
    from aimbat.models import AimbatStation
    from aimbat.plot import plot_seismograms, show_figure

    with Session(engine) as session:
        station = session.get(AimbatStation, station_id)
        fig, _ = plot_seismograms(station, return_fig=True)

    show_figure(fig)
    ```

    Building the figure reads the station from the database, so it happens inside
    the session; showing it blocks until the window is closed, so it happens
    outside.

Same scroll behaviour: scrolling pans traces, shift+scroll pans time.

## How the data are prepared

Both plots apply the same in-memory preprocessing before display. The files are
never modified.

1. **Detrend.** Remove the mean and linear trend.
2. **Resample.** To a common 10 Hz for consistent display.
3. **Normalise.** Each trace to unit amplitude, so shapes are comparable
    regardless of gain.

No filter is applied, since filters are parameters of a phase and these views
show the waveforms as imported. The filtered waveforms of a phase are seen in
its stack and matrix image. See [The ICCS Stack](iccs-stack.md).

## Excluding bad data

A seismogram is excluded from one phase by deselecting it (`select = False`),
and from the project by deleting it: see [Removing data](data.md#removing-data).
The file on disk is unaffected.

Deletion is for the obvious cases above; autoselect handles the rest via
`min_cc`.
