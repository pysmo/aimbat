"""Read models: short IDs with a session, and the observation listing."""

from collections.abc import Callable
from typing import Any

import pytest
from sqlmodel import Session, select

from aimbat.core import add_phase, initial_picks
from aimbat.core._snapshot import create_snapshot
from aimbat.core._validity import Validity
from aimbat.models import (
    AimbatEvent,
    AimbatEventRead,
    AimbatPhase,
    AimbatPhaseRead,
    AimbatSeismogram,
    AimbatSeismogramParametersRead,
    AimbatSeismogramRead,
    AimbatSnapshotRead,
    AimbatStation,
    AimbatStationRead,
)


@pytest.fixture
def phase(loaded_session: Session) -> AimbatPhase:
    event_id = loaded_session.exec(select(AimbatEvent.id)).first()
    assert event_id is not None
    return add_phase(loaded_session, event_id, "P", "Z")


def _first[T](session: Session, model: type[T]) -> T:
    record = session.exec(select(model)).first()
    assert record is not None
    return record


_READERS: dict[str, Callable[[Session, AimbatPhase], Callable[..., Any]]] = {
    "event": lambda s, p: lambda **kw: AimbatEventRead.from_event(p.event, **kw),
    "phase": lambda s, p: lambda **kw: AimbatPhaseRead.from_phase(p, **kw),
    "station": lambda s, p: (
        lambda **kw: AimbatStationRead.from_station(_first(s, AimbatStation), **kw)
    ),
    "seismogram": lambda s, p: (
        lambda **kw: AimbatSeismogramRead.from_seismogram(
            _first(s, AimbatSeismogram), **kw
        )
    ),
    "snapshot": lambda s, p: (
        lambda **kw: AimbatSnapshotRead.from_snapshot(
            create_snapshot(s, p, comment="test"), **kw
        )
    ),
}


@pytest.mark.parametrize("reader", _READERS.values(), ids=_READERS.keys())
def test_short_id_needs_a_session(
    loaded_session: Session,
    phase: AimbatPhase,
    reader: Callable[[Session, AimbatPhase], Callable[..., Any]],
) -> None:
    read = reader(loaded_session, phase)
    assert read().short_id is None
    short_id = read(session=loaded_session).short_id
    assert short_id is not None
    assert len(short_id) >= 2


def test_member_read(loaded_session: Session, phase: AimbatPhase) -> None:
    member = phase.seismogram_parameters[0]
    initial = initial_picks(loaded_session, phase)[member.seismogram_id]
    read = AimbatSeismogramParametersRead.from_parameters(
        member, initial, Validity.read(loaded_session, phase.id), loaded_session
    )
    assert read.seismogram_id == member.seismogram_id
    assert read.short_seismogram_id is not None
    assert read.initial_pick == initial
    assert read.delta_t is None
    assert read.phase_id == phase.id


def test_seismogram_read_lists_its_picks(loaded_session: Session) -> None:
    seismogram = _first(loaded_session, AimbatSeismogram)
    read = AimbatSeismogramRead.from_seismogram(seismogram)
    assert all(pick.phase_name in read.picks for pick in seismogram.picks)
