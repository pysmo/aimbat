"""Functional tests for `aimbat tool`.

Each test replaces the interactive widget with a stand-in that changes the
ICCS instance, as a user would, and checks what the command stores.
"""

from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest
from pandas import Timedelta
from sqlalchemy import Engine
from sqlmodel import Session, select

from aimbat import actions, core
from aimbat.models import AimbatEvent, AimbatPhaseParameters, AimbatSeismogramParameters
from aimbat.plot import _iccs as plot_iccs

_SHIFT = Timedelta(seconds=1)


def _event_and_phase(engine: Engine) -> tuple[UUID, UUID]:
    """Add the phase P on Z to the first event and return both IDs."""
    with Session(engine) as session:
        event_id = session.exec(select(AimbatEvent.id)).first()
        assert event_id is not None
    return event_id, actions.add_phase(event_id, "P", "Z")


@pytest.mark.parametrize(
    ("tool", "widget", "values"),
    [
        (
            "bandpass",
            "_update_bandpass",
            {
                "bandpass_apply": True,
                "bandpass_fmin": 0.3,
                "bandpass_fmax": 1.7,
                "corners": 3,
            },
        ),
        (
            "window",
            "_update_timewindow",
            {
                "window_pre": Timedelta(seconds=-11),
                "window_post": Timedelta(seconds=13),
            },
        ),
    ],
)
def test_phase_tool_stores_the_new_values(
    loaded_engine: Engine,
    cli: Callable[[str], None],
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    widget: str,
    values: dict[str, Any],
) -> None:
    event_id, phase_id = _event_and_phase(loaded_engine)

    def _set(iccs: Any, *args: object, **kwargs: object) -> None:
        for name, value in values.items():
            setattr(iccs, name, value)

    monkeypatch.setattr(plot_iccs, widget, _set)

    cli(f"tool {tool} --event-id {event_id}")

    with Session(loaded_engine) as session:
        parameters = session.exec(
            select(AimbatPhaseParameters).where(
                AimbatPhaseParameters.phase_id == phase_id
            )
        ).one()
        assert {name: getattr(parameters, name) for name in values} == values


def test_pick_tool_stores_refined_picks(
    loaded_engine: Engine,
    cli: Callable[[str], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    event_id, phase_id = _event_and_phase(loaded_engine)

    def _shift(iccs: Any, *args: object, **kwargs: object) -> None:
        for seismogram in iccs.seismograms:
            seismogram.refined_pick = seismogram.initial_pick + _SHIFT

    monkeypatch.setattr(plot_iccs, "_update_pick", _shift)

    cli(f"tool pick --event-id {event_id}")

    with Session(loaded_engine) as session:
        phase = core.get_phase(session, phase_id)
        expected = {
            seismogram_id: time + _SHIFT
            for seismogram_id, time in core.initial_picks(session, phase).items()
        }
        members = session.exec(
            select(AimbatSeismogramParameters).where(
                AimbatSeismogramParameters.phase_id == phase_id
            )
        ).all()
        stored = {m.seismogram_id: m.refined_pick for m in members}
        assert expected
        assert {k: stored[k] for k in expected} == expected


def test_failed_tool_leaves_no_changed_instance_cached(
    loaded_engine: Engine,
    cli: Callable[[str], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In a shell session the cache outlives the command."""
    event_id, phase_id = _event_and_phase(loaded_engine)
    bound = actions.prepare_iccs(phase_id)

    def _fail(iccs: Any, *args: object, **kwargs: object) -> None:
        iccs.window_post = Timedelta(seconds=13)
        raise RuntimeError("window closed abnormally")

    monkeypatch.setattr(plot_iccs, "_update_timewindow", _fail)

    with pytest.raises(RuntimeError, match="abnormally"):
        cli(f"tool window --event-id {event_id}")

    assert actions.prepare_iccs(phase_id) is not bound
