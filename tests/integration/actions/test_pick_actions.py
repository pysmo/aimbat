"""Deleting initial picks through `aimbat.actions.delete_picks`."""

import uuid

import pytest
from pandas import Timedelta
from sqlalchemy import Engine
from sqlalchemy.exc import NoResultFound
from sqlmodel import Session, select

from aimbat import actions, core
from aimbat.io import DataType
from aimbat.models import (
    AimbatPick,
    AimbatSeismogramParameters,
    AimbatSeismogramQuality,
)
from aimbat.types import SeismogramParameter


def _first_pick(engine: Engine) -> AimbatPick:
    with Session(engine) as session:
        pick = session.exec(select(AimbatPick)).first()
        assert pick is not None
        return pick


def _pick_keys(engine: Engine) -> set[tuple[uuid.UUID, str]]:
    with Session(engine) as session:
        return {
            (p.seismogram_id, p.phase_name)
            for p in session.exec(select(AimbatPick)).all()
        }


def _rows(engine: Engine) -> list[dict[str, object]]:
    with Session(engine) as session:
        return [
            row.model_dump()
            for model in (AimbatSeismogramParameters, AimbatSeismogramQuality)
            for row in session.exec(select(model)).all()
        ]


def test_delete_keeps_seismogram_parameters(phased_engine: Engine) -> None:
    pick = _first_pick(phased_engine)
    with Session(phased_engine) as session:
        member = session.exec(
            select(AimbatSeismogramParameters).where(
                AimbatSeismogramParameters.seismogram_id == pick.seismogram_id
            )
        ).one()
        phase_id = member.phase_id
    actions.prepare_iccs(phase_id, engine=phased_engine)
    actions.set_seismogram_parameters(
        phase_id,
        [pick.seismogram_id],
        {
            SeismogramParameter.FLIP: True,
            SeismogramParameter.SELECT: False,
            SeismogramParameter.REFINED_PICK: pick.time + Timedelta(seconds=1),
        },
        engine=phased_engine,
    )
    before = _rows(phased_engine)

    actions.delete_picks([pick.id], engine=phased_engine)

    assert (pick.seismogram_id, pick.phase_name) not in _pick_keys(phased_engine)
    assert _rows(phased_engine) == before


def test_re_add_writes_the_pick_again(loaded_engine: Engine) -> None:
    pick = _first_pick(loaded_engine)
    with Session(loaded_engine) as session:
        sourcename = session.get_one(
            AimbatPick, pick.id
        ).seismogram.datasource.sourcename
    actions.delete_picks([pick.id], engine=loaded_engine)
    (change,) = actions.add_data(
        [sourcename], DataType.SAC, engine=loaded_engine
    ).pick_changes
    assert (change.seismogram_id, change.phase_name, change.time) == (
        pick.seismogram_id,
        pick.phase_name,
        pick.time,
    )


def test_unknown_id_deletes_nothing(loaded_engine: Engine) -> None:
    pick = _first_pick(loaded_engine)
    with pytest.raises(NoResultFound, match="No pick found"):
        actions.delete_picks([pick.id, uuid.uuid4()], engine=loaded_engine)
    assert (pick.seismogram_id, pick.phase_name) in _pick_keys(loaded_engine)


def test_failure_part_way_deletes_nothing(
    loaded_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failure on the second pick undoes the deletion of the first."""
    with Session(loaded_engine) as session:
        ids = list(session.exec(select(AimbatPick.id)).all())[:2]
    before = _pick_keys(loaded_engine)
    real_delete = core.delete_pick
    calls = 0

    def _fail_second(session: Session, pick_id: uuid.UUID) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("simulated failure")
        real_delete(session, pick_id)

    monkeypatch.setattr(core, "delete_pick", _fail_second)

    with pytest.raises(RuntimeError):
        actions.delete_picks(ids, engine=loaded_engine)

    assert calls == 2
    assert _pick_keys(loaded_engine) == before
