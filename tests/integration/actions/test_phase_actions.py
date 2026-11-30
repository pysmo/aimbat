"""Phases through `aimbat.actions`: adding, deleting, aligning and snapshots."""

import shutil
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import ValidationError
from sqlalchemy import Engine
from sqlmodel import Session, select
from testkit.fixtures import ICCS_EVENTS_DIR

from aimbat import actions
from aimbat.io import DataType
from aimbat.models import (
    AimbatEvent,
    AimbatPhase,
    AimbatPick,
    AimbatSeismogram,
    AimbatSeismogramParameters,
    AimbatSnapshot,
)
from aimbat.types import SeismogramParameter


@pytest.fixture
def event_id(engine: Engine, tmp_path: Path) -> UUID:
    """One event of SAC files with P picks, and pP picks at the same times."""
    event_dir = next(d for d in sorted(ICCS_EVENTS_DIR.iterdir()) if d.is_dir())
    paths = [
        Path(shutil.copy(p, tmp_path / p.name))
        for p in sorted(event_dir.glob("*.BHZ"))[:6]
    ]
    actions.add_data(paths, DataType.SAC, engine=engine)
    with Session(engine) as session:
        for pick in session.exec(select(AimbatPick)).all():
            session.add(
                AimbatPick.model_validate(
                    {
                        "seismogram_id": pick.seismogram_id,
                        "phase_name": "pP",
                        "time": pick.time,
                    }
                )
            )
        session.commit()
        return session.exec(select(AimbatEvent.id)).one()


class TestAddAndDelete:
    def test_add_phase_commits_with_a_snapshot(
        self, engine: Engine, event_id: UUID
    ) -> None:
        phase_id = actions.add_phase(event_id, "P", "Z", engine=engine)
        with Session(engine) as session:
            phase = session.get_one(AimbatPhase, phase_id)
            assert len(phase.seismogram_parameters) == 6
            assert [s.automatic for s in phase.snapshots] == [True]

    def test_refused_phase_leaves_nothing(self, engine: Engine, event_id: UUID) -> None:
        with pytest.raises(ValueError):
            actions.add_phase(event_id, "P", "T", engine=engine)
        with pytest.raises(ValidationError):
            actions.add_phase(event_id, "P P", "Z", engine=engine)
        with Session(engine) as session:
            assert not session.exec(select(AimbatPhase)).all()
            assert not session.exec(select(AimbatSnapshot)).all()

    def test_failed_snapshot_fails_the_action(
        self, engine: Engine, event_id: UUID, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fail(*args: object, **kwargs: object) -> None:
            raise RuntimeError("snapshot failed")

        monkeypatch.setattr("aimbat.core._phase.create_snapshot", fail)
        with pytest.raises(RuntimeError, match="snapshot failed"):
            actions.add_phase(event_id, "P", "Z", engine=engine)
        with Session(engine) as session:
            assert not session.exec(select(AimbatPhase)).all()
            assert not session.exec(select(AimbatSeismogramParameters)).all()

    def test_delete_keeps_initial_picks(self, engine: Engine, event_id: UUID) -> None:
        phase_id = actions.add_phase(event_id, "P", "Z", engine=engine)
        actions.delete_phases([phase_id], engine=engine)
        with Session(engine) as session:
            assert not session.exec(select(AimbatSeismogramParameters)).all()
            assert len(session.exec(select(AimbatPick)).all()) == 12


class TestProcessing:
    def test_iccs_and_mccc_store_refined_picks(
        self, engine: Engine, event_id: UUID
    ) -> None:
        phase_id = actions.add_phase(event_id, "P", "Z", engine=engine)
        actions.run_iccs(phase_id, engine=engine)
        actions.run_mccc(phase_id, engine=engine)
        with Session(engine) as session:
            phase = session.get_one(AimbatPhase, phase_id)
            assert all(m.refined_pick is not None for m in phase.seismogram_parameters)
            assert phase.quality is not None
            assert phase.quality.mccc_rmse is not None

    def test_member_parameters_are_per_phase(
        self, engine: Engine, event_id: UUID
    ) -> None:
        p = actions.add_phase(event_id, "P", "Z", engine=engine)
        pp = actions.add_phase(event_id, "pP", "Z", engine=engine)
        with Session(engine) as session:
            seismogram_id = session.exec(select(AimbatSeismogram.id)).first()
        assert seismogram_id is not None
        actions.set_seismogram_parameters(
            p, [seismogram_id], {SeismogramParameter.FLIP: True}, engine=engine
        )
        with Session(engine) as session:
            flips = {
                m.phase_id: m.flip
                for m in session.exec(
                    select(AimbatSeismogramParameters).where(
                        AimbatSeismogramParameters.seismogram_id == seismogram_id
                    )
                ).all()
            }
        assert flips == {p: True, pp: False}

    def test_rollback_restores_refined_picks(
        self, engine: Engine, event_id: UUID
    ) -> None:
        phase_id = actions.add_phase(event_id, "P", "Z", engine=engine)
        actions.run_iccs(phase_id, engine=engine)
        snapshot_id = actions.create_snapshot(phase_id, "after ICCS", engine=engine)
        with Session(engine) as session:
            before = {
                m.seismogram_id: m.refined_pick
                for m in session.get_one(AimbatPhase, phase_id).seismogram_parameters
            }
        some = next(iter(before))
        actions.reset_seismogram_parameters(phase_id, [some], engine=engine)
        actions.rollback_to_snapshot(snapshot_id, engine=engine)
        with Session(engine) as session:
            after = {
                m.seismogram_id: m.refined_pick
                for m in session.get_one(AimbatPhase, phase_id).seismogram_parameters
            }
        assert after == before
