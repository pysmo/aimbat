"""Functions in `aimbat.core` that change the project leave committing to the caller."""

from collections.abc import Callable
from pathlib import Path
from uuid import UUID

import pytest
from pandas import Timedelta
from sqlalchemy.orm import Session as SASession
from sqlmodel import Session, col, select

from aimbat import core
from aimbat.io import DataType
from aimbat.models import (
    AimbatEvent,
    AimbatPhase,
    AimbatSeismogram,
    AimbatSnapshot,
    AimbatStation,
)
from aimbat.types import PhaseParameter, SeismogramParameter

type _Case = Callable[[Session], Callable[[], object]]
"""Prepares a call on a session and returns it. Preparation may commit."""


def _event(session: Session) -> AimbatEvent:
    event = session.exec(select(AimbatEvent)).first()
    assert event is not None
    return event


def _phase(session: Session) -> AimbatPhase:
    """The phase P on Z of the first event, added and committed if needed."""
    event = _event(session)
    phase = session.exec(
        select(AimbatPhase).where(AimbatPhase.event_id == event.id)
    ).first()
    if phase is None:
        phase = core.add_phase(session, event.id, "P", "Z")
        session.commit()
    return phase


def _member_id(session: Session) -> UUID:
    return _phase(session).seismogram_parameters[0].seismogram_id


def _seismogram(session: Session) -> AimbatSeismogram:
    seismogram = session.exec(select(AimbatSeismogram)).first()
    assert seismogram is not None
    return seismogram


def _snapshot_id(session: Session) -> UUID:
    core.create_snapshot(session, _phase(session))
    session.commit()
    return session.exec(
        select(AimbatSnapshot.id).order_by(col(AimbatSnapshot.time).desc())
    ).first()  # type: ignore[return-value]


def _rollback(session: Session) -> Callable[[], object]:
    snapshot_id = _snapshot_id(session)
    return lambda: core.rollback_to_snapshot(session, snapshot_id)


def _delete_snapshot(session: Session) -> Callable[[], object]:
    snapshot_id = _snapshot_id(session)
    return lambda: core.delete_snapshot(session, snapshot_id)


def _run_iccs(session: Session) -> Callable[[], object]:
    phase = _phase(session)
    bound = core.create_iccs_instance(session, phase)
    session.commit()
    return lambda: core.run_iccs(session, phase, bound.iccs, True, True)


def _run_mccc(session: Session) -> Callable[[], object]:
    phase = _phase(session)
    bound = core.create_iccs_instance(session, phase)
    session.commit()
    return lambda: core.run_mccc(session, phase, bound.iccs, False)


def _set_picks(session: Session) -> Callable[[], object]:
    phase = _phase(session)
    picks = core.initial_picks(session, phase)
    seismogram_id, time = next(iter(picks.items()))
    return lambda: core.set_seismogram_picks(
        session, phase.id, {seismogram_id: time + Timedelta(seconds=1)}
    )


def _prune(session: Session) -> Callable[[], object]:
    Path(_seismogram(session).datasource.sourcename).unlink()
    return lambda: core.prune_project(session, "all")


def _station_id(session: Session) -> UUID:
    station = session.exec(select(AimbatStation)).first()
    assert station is not None
    return station.id


_CASES: dict[str, _Case] = {
    "delete_event": lambda s: lambda: core.delete_event(s, _event(s).id),
    "add_phase": lambda s: lambda: core.add_phase(s, _event(s).id, "pP", "Z"),
    "delete_phase": lambda s: lambda: core.delete_phase(s, _phase(s).id),
    "toggle_phase_completed": lambda s: (
        lambda: core.toggle_phase_completed(s, _phase(s).id)
    ),
    "set_phase_parameters": lambda s: (
        lambda: core.set_phase_parameters(s, _phase(s).id, {PhaseParameter.MIN_CC: 0.3})
    ),
    "save_note": lambda s: lambda: core.save_note(s, "event", _event(s).id, "note"),
    "delete_station": lambda s: lambda: core.delete_station(s, _station_id(s)),
    "delete_seismogram": lambda s: lambda: core.delete_seismogram(s, _seismogram(s).id),
    "delete_pick": lambda s: lambda: core.delete_pick(s, _seismogram(s).picks[0].id),
    "set_seismogram_parameters": lambda s: (
        lambda: core.set_seismogram_parameters(
            s, _phase(s).id, [_member_id(s)], {SeismogramParameter.FLIP: True}
        )
    ),
    "set_seismogram_picks": _set_picks,
    "reset_seismogram_parameters": lambda s: (
        lambda: core.reset_seismogram_parameters(s, _phase(s).id, [_member_id(s)])
    ),
    "create_snapshot": lambda s: lambda: core.create_snapshot(s, _phase(s)),
    "rollback_to_snapshot": _rollback,
    "delete_snapshot": _delete_snapshot,
    "create_iccs_instance": lambda s: lambda: core.create_iccs_instance(s, _phase(s)),
    "run_iccs": _run_iccs,
    "run_mccc": _run_mccc,
    "prune_project": _prune,
}


def _forbid_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    def _commit(self: SASession) -> None:
        raise AssertionError("aimbat.core committed")

    monkeypatch.setattr(SASession, "commit", _commit)


@pytest.mark.parametrize("case", _CASES.values(), ids=_CASES.keys())
def test_does_not_commit(
    loaded_session: Session, monkeypatch: pytest.MonkeyPatch, case: _Case
) -> None:
    _phase(loaded_session)
    call = case(loaded_session)
    _forbid_commit(monkeypatch)

    call()


def test_add_data_does_not_commit(
    patched_session: Session, sac_file_good: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _forbid_commit(monkeypatch)

    core.add_data_to_project(patched_session, [sac_file_good], DataType.SAC)
