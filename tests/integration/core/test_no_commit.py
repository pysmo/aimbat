"""Functions in `aimbat.core` that change the project leave committing to the caller."""

import inspect
from collections.abc import Callable
from pathlib import Path
from uuid import UUID

import pytest
from pandas import Timedelta
from project_db import first
from sqlalchemy.orm import Session as SASession
from sqlmodel import Session, col, select

from aimbat import core
from aimbat.io import DataType
from aimbat.models import (
    AimbatEvent,
    AimbatPhase,
    AimbatSeismogram,
    AimbatSensor,
    AimbatSnapshot,
    AimbatStation,
)
from aimbat.types import PhaseParameter, SeismogramParameter

type _Case = Callable[[Session], Callable[[], object]]
"""Prepares a call on a session and returns it. Preparation may commit."""


def _phase(session: Session) -> AimbatPhase:
    """The phase P on Z of the first event, added and committed if needed."""
    event = first(session, AimbatEvent)
    phase = session.exec(
        select(AimbatPhase).where(AimbatPhase.event_id == event.id)
    ).first()
    if phase is None:
        phase = core.add_phase(session, event.id, "P", "Z")
        session.commit()
    return phase


def _member_id(session: Session) -> UUID:
    return _phase(session).seismogram_parameters[0].seismogram_id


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


def _write_back(session: Session) -> Callable[[], object]:
    phase = _phase(session)
    bound = core.create_iccs_instance(session, phase)
    session.commit()
    return lambda: core.write_back_seismograms(session, phase.id, bound.iccs)


def _prune(session: Session) -> Callable[[], object]:
    Path(first(session, AimbatSeismogram).datasource.sourcename).unlink()
    return lambda: core.prune_project(session, "all")


_CASES: dict[str, _Case] = {
    "delete_event": lambda s: lambda: core.delete_event(s, first(s, AimbatEvent).id),
    "add_phase": lambda s: (
        lambda: core.add_phase(s, first(s, AimbatEvent).id, "pP", "Z")
    ),
    "delete_phase": lambda s: lambda: core.delete_phase(s, _phase(s).id),
    "toggle_phase_completed": lambda s: (
        lambda: core.toggle_phase_completed(s, _phase(s).id)
    ),
    "set_phase_parameters": lambda s: (
        lambda: core.set_phase_parameters(s, _phase(s).id, {PhaseParameter.MIN_CC: 0.3})
    ),
    "save_note": lambda s: (
        lambda: core.save_note(s, "event", first(s, AimbatEvent).id, "note")
    ),
    "delete_station": lambda s: (
        lambda: core.delete_station(s, first(s, AimbatStation).id)
    ),
    "delete_sensor": lambda s: lambda: core.delete_sensor(s, first(s, AimbatSensor).id),
    "delete_seismogram": lambda s: (
        lambda: core.delete_seismogram(s, first(s, AimbatSeismogram).id)
    ),
    "delete_pick": lambda s: (
        lambda: core.delete_pick(s, first(s, AimbatSeismogram).picks[0].id)
    ),
    "set_seismogram_parameters": lambda s: (
        lambda: core.set_seismogram_parameters(
            s, _phase(s).id, [_member_id(s)], {SeismogramParameter.FLIP: True}
        )
    ),
    "set_seismogram_picks": _set_picks,
    "reset_seismogram_parameters": lambda s: (
        lambda: core.reset_seismogram_parameters(s, _phase(s).id, [_member_id(s)])
    ),
    "create_member_parameters": lambda s: (
        lambda: core.create_member_parameters(s, _phase(s))
    ),
    "create_snapshot": lambda s: lambda: core.create_snapshot(s, _phase(s)),
    "rollback_to_snapshot": _rollback,
    "delete_snapshot": _delete_snapshot,
    "create_iccs_instance": lambda s: lambda: core.create_iccs_instance(s, _phase(s)),
    "run_iccs": _run_iccs,
    "run_mccc": _run_mccc,
    "write_back_seismograms": _write_back,
    "prune_project": _prune,
}


_READS = frozenset(
    {
        "build_iccs_from_snapshot",
        "current_instance_digest",
        "initial_picks",
        "member_seismograms",
        "resolve_event",
        "resolve_phase",
        "validate_iccs_construction",
    }
)
"""Functions of `aimbat.core` that take a session and only read from it.

Functions named `dump_*` or `get_*` are reads by name and are not listed.
"""


def _takes_a_session(name: str) -> bool:
    function = getattr(core, name)
    if not inspect.isfunction(function):
        return False
    parameters = inspect.signature(function, eval_str=True).parameters.values()
    return any(parameter.annotation is Session for parameter in parameters)


def test_every_writing_function_is_checked() -> None:
    """Each function of `aimbat.core` that takes a session is a case or a read."""
    with_session = {name for name in core.__all__ if _takes_a_session(name)}
    checked = set(_CASES) | {"add_data_to_project"} | _READS
    unchecked = {
        name
        for name in with_session - checked
        if not name.startswith(("dump_", "get_"))
    }

    assert not unchecked, f"Add a case or a read entry for: {sorted(unchecked)}"
    assert checked <= with_session, f"Not in aimbat.core: {checked - with_session}"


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
