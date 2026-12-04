"""AIMBAT command line interface entrypoint for all other commands.

This is the main command line interface for AIMBAT. It must be executed with a
command (as specified below) to actually do anything. Help for individual
commands is available by typing `aimbat COMMAND --help`.

## IDs

Every record in AIMBAT (event, seismogram, station, sensor, snapshot, …) has a
UUID.
Tables display each UUID truncated to the shortest prefix that is unique within
that table. When a command asks for an ID you may supply any prefix long enough
to identify the record unambiguously, from the shortest displayed prefix up to
the full UUID. Dashes are optional.
"""

import sys
from importlib import metadata

from cyclopts import App
from rich.console import Console

import aimbat._cli as cli


def _installed_version() -> str:
    """Return the installed version of AIMBAT, or "unknown" if it cannot be read."""
    try:
        return str(metadata.version("aimbat"))
    except Exception:
        return "unknown"


__version__ = _installed_version()

console = Console()

app = App(
    name="aimbat",
    version=__version__,
    help=__doc__,
    help_format="markdown",
    console=console,
)
app.command(cli.align)
app.command(cli.data)
app.command(cli.db)
app.command(cli.event)
app.command(cli.phase)
app.command(cli.pick)
app.command(cli.tool)
app.command(cli.plot)
app.command(cli.project)
app.command(cli.seismogram)
app.command(cli.sensor)
app.command(cli.snapshot)
app.command(cli.station)
app.command(cli.utils)
app.command(cli.shell)
app.command(cli.tui)


def main() -> None:
    """Run the AIMBAT CLI, printing a full traceback on an unhandled exception.

    Uses a dedicated stderr console rather than the module-level `console`
    (stdout), matching every other error path in `_cli/common/_decorators.py`.

    Configures logging first: importing AIMBAT deliberately leaves the
    process's loguru setup untouched, so the entrypoint that owns the process
    is where the log file is opened.
    """
    from aimbat.logger import configure_logging

    configure_logging()

    try:
        app()
    except Exception:
        Console(stderr=True).print_exception(show_locals=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
