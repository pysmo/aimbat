"""Every non-interactive command runs once against a phased project.

What each command does is tested elsewhere. These tests only check that it
exits with 0 and raises nothing, so a command that no other test reaches
cannot break unnoticed.
"""

from collections.abc import Callable, Iterator

import pytest
from cyclopts import App
from project_db import first
from sqlalchemy import Engine
from sqlmodel import Session, select

from aimbat import actions
from aimbat.app import app as aimbat_app
from aimbat.models import AimbatEvent, AimbatPhase, AimbatPick, AimbatSeismogram

_RUNS = {
    "align iccs": "align iccs --event {event}",
    "align mccc": "align mccc --event {event}",
    "data add": "data add {source}",
    "data dump": "data dump",
    "data list": "data list --event {event}",
    "data prune": "data prune --event {event}",
    "db current": "db current",
    "db upgrade": "db upgrade",
    "event delete": "event delete --event {event} --yes",
    "event dump": "event dump",
    "event list": "event list",
    "event note read": "event note read --event {event}",
    "phase add": "phase add S Z --event {event}",
    "phase completed": "phase completed --event {event}",
    "phase delete": "phase delete --event {event} --yes",
    "phase dump": "phase dump",
    "phase list": "phase list --event {event}",
    "phase parameter dump": "phase parameter dump",
    "phase parameter get": "phase parameter get min-cc --event {event}",
    "phase parameter list": "phase parameter list --event {event}",
    "phase parameter set": "phase parameter set min-cc 0.5 --event {event}",
    "phase quality dump": "phase quality dump",
    "phase quality list": "phase quality list --event {event}",
    "pick delete": "pick delete --id {pick} --yes",
    "pick dump": "pick dump",
    "pick list": "pick list --event {event}",
    "project info": "project info",
    "seismogram delete": "seismogram delete --id {seismogram} --yes",
    "seismogram dump": "seismogram dump",
    "seismogram list": "seismogram list --event {event}",
    "seismogram note read": "seismogram note read --id {seismogram}",
    "seismogram parameter dump": "seismogram parameter dump --event {event}",
    "seismogram parameter get": "seismogram parameter get select --id {seismogram}",
    "seismogram parameter list": "seismogram parameter list --event {event}",
    "seismogram parameter reset": "seismogram parameter reset --id {seismogram}",
    "seismogram parameter set": (
        "seismogram parameter set select false --id {seismogram}"
    ),
    "snapshot create": "snapshot create --event {event}",
    "snapshot delete": "snapshot delete --id {snapshot} --yes",
    "snapshot details": "snapshot details --id {snapshot}",
    "snapshot dump": "snapshot dump",
    "snapshot list": "snapshot list --event {event}",
    "snapshot note read": "snapshot note read --id {snapshot}",
    "snapshot preview": "snapshot preview --id {snapshot}",
    "snapshot quality dump": "snapshot quality dump",
    "snapshot quality list": "snapshot quality list --event {event}",
    "snapshot results": "snapshot results --id {snapshot}",
    "snapshot rollback": "snapshot rollback --id {snapshot} --yes",
    "sensor delete": "sensor delete --id {sensor} --yes",
    "sensor dump": "sensor dump",
    "sensor list": "sensor list --event {event}",
    "station delete": "station delete --id {station} --yes",
    "station dump": "station dump",
    "station list": "station list --event {event}",
    "station note read": "station note read --id {station}",
    "utils completion show": "utils completion show --shell bash",
    "utils lookup": "utils lookup --id {event}",
    "utils settings": "utils settings",
}

_EXCLUDED = {
    "event note edit": "opens an editor",
    "seismogram note edit": "opens an editor",
    "snapshot note edit": "opens an editor",
    "station note edit": "opens an editor",
    "plot matrix": "opens a plot window, wiring in test_cli_plot.py",
    "plot seismograms": "opens a plot window, wiring in test_cli_plot.py",
    "plot stack": "opens a plot window, wiring in test_cli_plot.py",
    "station plotseis": "opens a plot window",
    "tool bandpass": "opens a plot window, wiring in test_cli_tool.py",
    "tool cc": "opens a plot window",
    "tool pick": "opens a plot window, wiring in test_cli_tool.py",
    "tool window": "opens a plot window, wiring in test_cli_tool.py",
    "project create": "acts on the project file, in test_cli_project.py",
    "project delete": "acts on the project file, in test_cli_project.py",
    "utils completion install": "writes to the shell configuration",
    "utils sampledata delete": "acts on the sample data directory",
    "utils sampledata download": "needs the network",
    "shell": "interactive",
    "tui": "interactive",
}


def _commands(app: App, path: tuple[str, ...] = ()) -> Iterator[str]:
    for name in app:
        if name.startswith("-"):
            continue
        command = app[name]
        if command.default_command is not None:
            yield " ".join((*path, name))
        yield from _commands(command, (*path, name))


def test_every_command_runs_or_is_excluded() -> None:
    assert not set(_RUNS) & set(_EXCLUDED)
    assert set(_RUNS) | set(_EXCLUDED) == set(_commands(aimbat_app))


@pytest.fixture
def ids(phased_engine: Engine) -> dict[str, str]:
    """IDs to fill the templates with, after an ICCS and an MCCC run."""
    with Session(phased_engine) as session:
        event = first(session, AimbatEvent)
        phase_id = session.exec(
            select(AimbatPhase.id).where(AimbatPhase.event_id == event.id)
        ).one()
        pick = session.exec(
            select(AimbatPick)
            .join(AimbatSeismogram)
            .where(AimbatSeismogram.event_id == event.id)
        ).first()
        assert pick is not None
        seismogram = pick.seismogram
        values = {
            "event": str(event.id),
            "pick": str(pick.id),
            "seismogram": str(seismogram.id),
            "source": seismogram.datasource.sourcename,
            "sensor": str(seismogram.sensor_id),
            "station": str(seismogram.station.id),
        }
    actions.run_iccs(phase_id)
    actions.run_mccc(phase_id)
    values["snapshot"] = str(actions.create_snapshot(phase_id))
    return values


@pytest.mark.parametrize("command", sorted(_RUNS))
def test_command_runs(
    command: str,
    ids: dict[str, str],
    cli: Callable[[list[str]], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A declined or unreadable prompt exits with 0 and would pass unnoticed.
    def _no_prompt(*args: object, **kwargs: object) -> bool:
        raise AssertionError("the command prompted")

    monkeypatch.setattr("rich.prompt.Confirm.ask", _no_prompt)

    cli([token.format(**ids) for token in _RUNS[command].split()])
