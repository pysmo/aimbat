"""Functional tests for `aimbat plot`: what each command passes to the plotting call."""

from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy import Engine
from sqlmodel import Session, select

import aimbat.plot
from aimbat import core
from aimbat.models import AimbatEvent, AimbatPhase


def _first_event(engine: Engine) -> AimbatEvent:
    with Session(engine) as session:
        event = session.exec(select(AimbatEvent)).first()
        assert event is not None
        return event


@pytest.mark.parametrize("command", ["stack", "matrix"])
@pytest.mark.parametrize(
    ("flags", "context", "all_seismograms"),
    [("", True, False), (" --no-context --all", False, True)],
)
def test_iccs_plots_get_the_phase_instance(
    phased_engine: Engine,
    cli: Callable[[str], None],
    monkeypatch: pytest.MonkeyPatch,
    command: str,
    flags: str,
    context: bool,
    all_seismograms: bool,
) -> None:
    event_id = _first_event(phased_engine).id
    calls: list[tuple[set[Any], bool, bool]] = []

    def _record(iccs: Any, context: bool, **kwargs: Any) -> None:
        ids = {seismogram.extra["id"] for seismogram in iccs.seismograms}
        calls.append((ids, context, kwargs["all_seismograms"]))

    function = {"stack": "plot_stack", "matrix": "plot_matrix_image"}[command]
    monkeypatch.setattr(aimbat.plot, function, _record)

    cli(f"plot {command} --event-id {event_id}{flags}")

    with Session(phased_engine) as session:
        phase = session.exec(
            select(AimbatPhase).where(AimbatPhase.event_id == event_id)
        ).one()
        members = set(core.initial_picks(session, phase))
    assert calls == [(members, context, all_seismograms)]


def test_seismograms_plot_shows_the_event_figure(
    loaded_engine: Engine,
    cli: Callable[[str], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    event_id = _first_event(loaded_engine).id
    figure = object()
    plotted: list[Any] = []
    shown: list[object] = []

    def _plot(event: AimbatEvent, **kwargs: Any) -> tuple[object, None]:
        plotted.append(event.id)
        return figure, None

    monkeypatch.setattr(aimbat.plot, "plot_seismograms", _plot)
    monkeypatch.setattr(aimbat.plot, "show_figure", shown.append)

    cli(f"plot seismograms --event-id {event_id}")

    assert plotted == [event_id]
    assert shown == [figure]
