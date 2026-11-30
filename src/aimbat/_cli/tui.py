"""Launch the AIMBAT terminal user interface."""

from cyclopts import App

from .common import DebugParameter, handle_issues

app = App(name="tui", help=__doc__, help_format="markdown")


@app.default
@handle_issues
def cli_tui(*, _: DebugParameter = DebugParameter()) -> None:
    """Launch the AIMBAT terminal user interface."""
    from aimbat._tui.app import main
    from aimbat.core import ignore_run_summary_warnings

    # Alignment notifications report these. Set here, before the worker
    # threads start, because the filters are process-wide.
    ignore_run_summary_warnings()
    main()
