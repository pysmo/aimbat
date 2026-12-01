"""Launch interactive tools for refined picks and processing parameters.

Each subcommand opens an interactive matplotlib plot for one phase of an
event. Use `--event-id`, `--phase` and `--component` (or the
`DEFAULT_EVENT_ID`, `DEFAULT_PHASE` and `DEFAULT_COMPONENT` environment
variables) to choose which phase to work with. Interact with the plot (click or scroll, depending
on the tool) to set the chosen value, then close the window to save it.

No database session is open while the window is, so an open plot holds no
database connection. The new value is saved once the window closes.
"""

from typing import Annotated

from cyclopts import App

from .common import (
    CAUSAL_DEFAULTS,
    IccsPlotParameters,
    PhaseDebugParameters,
    handle_issues,
)
from .common import (
    causal as causal_param,
)
from .common import (
    use_matrix_image as use_matrix_image_param,
)

app = App(name="tool", help=__doc__, help_format="markdown")


@app.command(name="bandpass")
@handle_issues
def cli_update_bandpass(
    *,
    phase_parameters: PhaseDebugParameters,
    iccs_plot_parameters: IccsPlotParameters = IccsPlotParameters(),
    use_matrix_image: Annotated[bool, use_matrix_image_param()] = False,
) -> None:
    """Interactively update the bandpass filter parameters of a phase.

    Opens an interactive plot with controls for enabling/disabling the bandpass
    filter and adjusting the minimum and maximum frequencies. Close the window
    to save the updated parameters.
    """
    from aimbat.actions import (
        discard_cached_iccs_on_failure,
        prepare_iccs,
        set_phase_parameters,
    )
    from aimbat.plot import update_bandpass

    phase_id = phase_parameters.phase_id()
    with discard_cached_iccs_on_failure(phase_id):
        bound = prepare_iccs(phase_id)
        changes = update_bandpass(
            bound.iccs,
            context=iccs_plot_parameters.context,
            all_seismograms=iccs_plot_parameters.all_seismograms,
            use_matrix_image=use_matrix_image,
            return_fig=False,
        )
        set_phase_parameters(phase_id, changes)


@app.command(name="pick")
@handle_issues
def cli_update_pick(
    *,
    phase_parameters: PhaseDebugParameters,
    iccs_plot_parameters: IccsPlotParameters = IccsPlotParameters(),
    use_matrix_image: Annotated[bool, use_matrix_image_param()] = False,
    causal: Annotated[bool, causal_param()] = CAUSAL_DEFAULTS["pick"],
) -> None:
    """Interactively pick a new arrival time for the members of a phase.

    Opens an interactive plot. A click places the new pick, and closing the
    window saves it as the refined pick of each member.
    """
    from aimbat.actions import (
        discard_cached_iccs_on_failure,
        prepare_iccs,
        set_picks,
    )
    from aimbat.plot import update_pick

    phase_id = phase_parameters.phase_id()
    with discard_cached_iccs_on_failure(phase_id):
        bound = prepare_iccs(phase_id)
        picks = update_pick(
            bound.iccs,
            context=iccs_plot_parameters.context,
            all_seismograms=iccs_plot_parameters.all_seismograms,
            use_matrix_image=use_matrix_image,
            causal=causal,
            return_fig=False,
        )
        set_picks(phase_id, picks)


@app.command(name="window")
@handle_issues
def cli_pick_timewindow(
    *,
    phase_parameters: PhaseDebugParameters,
    iccs_plot_parameters: IccsPlotParameters = IccsPlotParameters(),
    use_matrix_image: Annotated[bool, use_matrix_image_param()] = False,
    causal: Annotated[bool, causal_param()] = CAUSAL_DEFAULTS["window"],
) -> None:
    """Interactively pick a new cross-correlation time window for a phase.

    Opens an interactive plot. Clicks set the left and right window
    boundaries, and closing the window saves them. The window controls which portion of each
    seismogram is used during ICCS alignment.
    """
    from aimbat.actions import (
        discard_cached_iccs_on_failure,
        prepare_iccs,
        set_phase_parameters,
    )
    from aimbat.plot import update_timewindow

    phase_id = phase_parameters.phase_id()
    with discard_cached_iccs_on_failure(phase_id):
        bound = prepare_iccs(phase_id)
        changes = update_timewindow(
            bound.iccs,
            iccs_plot_parameters.context,
            all_seismograms=iccs_plot_parameters.all_seismograms,
            use_matrix_image=use_matrix_image,
            causal=causal,
            return_fig=False,
        )
        set_phase_parameters(phase_id, changes)


@app.command(name="cc")
@handle_issues
def cli_pick_min_cc(
    *,
    phase_parameters: PhaseDebugParameters,
    iccs_plot_parameters: IccsPlotParameters = IccsPlotParameters(),
    use_matrix_image: Annotated[bool, use_matrix_image_param()] = True,
    causal: Annotated[bool, causal_param()] = CAUSAL_DEFAULTS["cc"],
) -> None:
    """Interactively pick a new minimum cross-correlation for auto-selection.

    Opens an interactive plot. Scrolling sets the cc threshold. Members
    whose cross-correlation with the stack falls below this value will be
    automatically de-selected when running ICCS with `--autoselect`.
    """
    from aimbat.actions import (
        discard_cached_iccs_on_failure,
        prepare_iccs,
        set_phase_parameters,
    )
    from aimbat.plot import update_min_cc

    phase_id = phase_parameters.phase_id()
    with discard_cached_iccs_on_failure(phase_id):
        bound = prepare_iccs(phase_id)
        changes = update_min_cc(
            bound.iccs,
            iccs_plot_parameters.context,
            all_seismograms=iccs_plot_parameters.all_seismograms,
            causal=causal,
            return_fig=False,
        )
        set_phase_parameters(phase_id, changes)


if __name__ == "__main__":
    app()
