"""The deletion lifecycle of `MODEL_phases.md`, tested against `aimbat.actions`.

Deleting a seismogram deletes its initial picks and its parameters in every
phase. Deleting a station or an event cascades through its seismograms, and
deleting an event also deletes its phases. Prune deletes seismograms the same
way and takes no snapshot. Frozen snapshot copies outlive the seismogram.
"""

import uuid
from pathlib import Path

import pytest
from sqlalchemy import Engine
from sqlmodel import Session, SQLModel, col, select

from aimbat import actions
from aimbat.io import DataType
from aimbat.models import (
    AimbatDataSource,
    AimbatEvent,
    AimbatPhase,
    AimbatPhaseParameters,
    AimbatPick,
    AimbatSeismogram,
    AimbatSeismogramParameters,
    AimbatSeismogramParametersSnapshot,
    AimbatSeismogramQuality,
    AimbatSeismogramQualitySnapshot,
    AimbatSnapshot,
)


def _event_ids(engine: Engine) -> list[uuid.UUID]:
    with Session(engine) as session:
        return list(session.exec(select(AimbatEvent.id)).all())


def _rows(engine: Engine, model: type[SQLModel], **where: object) -> list[SQLModel]:
    statement = select(model)
    for name, value in where.items():
        statement = statement.where(col(getattr(model, name)) == value)
    with Session(engine) as session:
        return list(session.exec(statement).all())


def _count(engine: Engine, model: type[SQLModel], **where: object) -> int:
    return len(_rows(engine, model, **where))


@pytest.fixture
def phases(loaded_engine: Engine) -> list[uuid.UUID]:
    """The phases P and pP on Z of the first event, with ICCS quality written."""
    event_id = _event_ids(loaded_engine)[0]
    phase_ids = [actions.add_phase(event_id, name, "Z") for name in ("P", "pP")]
    actions.prepare_iccs(phase_ids[0])
    return phase_ids


@pytest.fixture
def victim(loaded_engine: Engine, phases: list[uuid.UUID]) -> uuid.UUID:
    """A member of both phases with an initial pick and ICCS quality."""
    with Session(loaded_engine) as session:
        member = session.exec(
            select(AimbatSeismogramParameters).where(
                AimbatSeismogramParameters.phase_id == phases[0]
            )
        ).first()
        assert member is not None
        assert member.seismogram.picks
        return member.seismogram_id


def _quality_ids(engine: Engine, seismogram_id: uuid.UUID) -> list[uuid.UUID]:
    with Session(engine) as session:
        return list(
            session.exec(
                select(AimbatSeismogramQuality.id)
                .join(AimbatSeismogramParameters)
                .where(AimbatSeismogramParameters.seismogram_id == seismogram_id)
            ).all()
        )


def _assert_seismogram_gone(engine: Engine, seismogram_id: uuid.UUID) -> None:
    for model in (AimbatPick, AimbatSeismogramParameters, AimbatDataSource):
        assert not _count(engine, model, seismogram_id=seismogram_id), model
    with Session(engine) as session:
        assert session.get(AimbatSeismogram, seismogram_id) is None


class TestDeleteSeismogram:
    def test_deletes_its_picks_and_its_parameters_in_every_phase(
        self, loaded_engine: Engine, phases: list[uuid.UUID], victim: uuid.UUID
    ) -> None:
        members = {
            p: _count(loaded_engine, AimbatSeismogramParameters, phase_id=p)
            for p in phases
        }
        picks = _count(loaded_engine, AimbatPick)
        victim_picks = _count(loaded_engine, AimbatPick, seismogram_id=victim)
        quality = _quality_ids(loaded_engine, victim)
        assert quality

        actions.delete_seismograms([victim])

        _assert_seismogram_gone(loaded_engine, victim)
        with Session(loaded_engine) as session:
            assert all(session.get(AimbatSeismogramQuality, q) is None for q in quality)
        assert _count(loaded_engine, AimbatPick) == picks - victim_picks
        for phase_id in phases:
            assert (
                _count(loaded_engine, AimbatSeismogramParameters, phase_id=phase_id)
                == members[phase_id] - 1
            )
        assert _count(loaded_engine, AimbatPhase) == len(phases)

    def test_frozen_snapshot_copies_stay(
        self, loaded_engine: Engine, phases: list[uuid.UUID], victim: uuid.UUID
    ) -> None:
        (snapshot,) = _rows(loaded_engine, AimbatSnapshot, phase_id=phases[0])
        assert isinstance(snapshot, AimbatSnapshot)

        actions.delete_seismograms([victim])

        for model in (
            AimbatSeismogramParametersSnapshot,
            AimbatSeismogramQualitySnapshot,
        ):
            assert _count(
                loaded_engine, model, snapshot_id=snapshot.id, seismogram_id=victim
            ), model

    def test_re_adding_its_source_restores_it(
        self, loaded_engine: Engine, phases: list[uuid.UUID], victim: uuid.UUID
    ) -> None:
        """The next `data add` writes the picks again, with default parameters."""
        (source,) = _rows(loaded_engine, AimbatDataSource, seismogram_id=victim)
        assert isinstance(source, AimbatDataSource)
        picks = {
            p.phase_name: p.time
            for p in _rows(loaded_engine, AimbatPick, seismogram_id=victim)
            if isinstance(p, AimbatPick)
        }
        actions.delete_seismograms([victim])

        actions.add_data([Path(source.sourcename)], DataType(source.datatype))

        with Session(loaded_engine) as session:
            (seismogram,) = session.exec(
                select(AimbatSeismogram)
                .join(AimbatDataSource)
                .where(AimbatDataSource.sourcename == source.sourcename)
            ).all()
            assert {p.phase_name: p.time for p in seismogram.picks} == picks
            assert sorted(m.phase_id for m in seismogram.parameters) == sorted(phases)
            assert not any(m.flip or not m.select for m in seismogram.parameters)


class TestDeleteStationAndEvent:
    def test_deleting_a_station_deletes_its_seismograms_only(
        self, loaded_engine: Engine, phases: list[uuid.UUID], victim: uuid.UUID
    ) -> None:
        with Session(loaded_engine) as session:
            station_id = session.get_one(AimbatSeismogram, victim).station_id
            doomed = list(
                session.exec(
                    select(AimbatSeismogram.id).where(
                        AimbatSeismogram.station_id == station_id
                    )
                ).all()
            )
        seismograms = _count(loaded_engine, AimbatSeismogram)

        actions.delete_stations([station_id])

        for seismogram_id in doomed:
            _assert_seismogram_gone(loaded_engine, seismogram_id)
        assert _count(loaded_engine, AimbatSeismogram) == seismograms - len(doomed)
        assert _count(loaded_engine, AimbatPhase) == len(phases)

    def test_deleting_an_event_deletes_its_phases_and_seismograms(
        self, loaded_engine: Engine, phases: list[uuid.UUID]
    ) -> None:
        event_id, other_id = _event_ids(loaded_engine)[:2]
        other_phase = actions.add_phase(other_id, "P", "Z")
        with Session(loaded_engine) as session:
            doomed = list(
                session.exec(
                    select(AimbatSeismogram.id).where(
                        AimbatSeismogram.event_id == event_id
                    )
                ).all()
            )
        other_seismograms = _count(loaded_engine, AimbatSeismogram, event_id=other_id)

        actions.delete_events([event_id])

        for seismogram_id in doomed:
            _assert_seismogram_gone(loaded_engine, seismogram_id)
        for phase_id in phases:
            assert not _count(loaded_engine, AimbatPhaseParameters, phase_id=phase_id)
            assert not _count(loaded_engine, AimbatSnapshot, phase_id=phase_id)
        assert [p.id for p in _rows(loaded_engine, AimbatPhase)] == [other_phase]  # type: ignore[attr-defined]
        assert (
            _count(loaded_engine, AimbatSeismogram, event_id=other_id)
            == other_seismograms
        )


class TestPrune:
    def test_deletes_like_seismogram_delete_and_takes_no_snapshot(
        self, loaded_engine: Engine, phases: list[uuid.UUID], victim: uuid.UUID
    ) -> None:
        (source,) = _rows(loaded_engine, AimbatDataSource, seismogram_id=victim)
        assert isinstance(source, AimbatDataSource)
        Path(source.sourcename).unlink()
        snapshots = _count(loaded_engine, AimbatSnapshot)
        seismograms = _count(loaded_engine, AimbatSeismogram)

        result = actions.prune_data("all", confirm=lambda _: True)

        assert result.pruned
        assert [o.seismogram_id for o in result.orphans] == [victim]
        _assert_seismogram_gone(loaded_engine, victim)
        assert _count(loaded_engine, AimbatSeismogram) == seismograms - 1
        assert _count(loaded_engine, AimbatSnapshot) == snapshots
        assert _count(loaded_engine, AimbatPhase) == len(phases)
