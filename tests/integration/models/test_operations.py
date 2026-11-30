"""The count properties of events, phases and snapshots."""

import pytest
from project_db import first
from sqlmodel import Session, select

from aimbat.core._snapshot import create_snapshot
from aimbat.models import AimbatEvent, AimbatPhase, AimbatPick


@pytest.fixture
def event(loaded_session: Session) -> AimbatEvent:
    return first(loaded_session, AimbatEvent)


def _refreshed[T](session: Session, record: T) -> T:
    session.commit()
    session.refresh(record)
    return record


class TestEventCounts:
    def test_seismograms_stations_and_phases(
        self, loaded_session: Session, event: AimbatEvent, loaded_phase: AimbatPhase
    ) -> None:
        event = _refreshed(loaded_session, event)
        assert event.seismogram_count == len(event.seismograms)
        assert event.station_count == len({s.station_id for s in event.seismograms})
        assert event.phase_count == 1
        assert event.snapshot_count == 1


class TestPhaseCounts:
    def test_members_with_and_without_a_pick(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        unpicked = loaded_phase.seismogram_parameters[0].seismogram_id
        loaded_session.delete(
            loaded_session.exec(
                select(AimbatPick)
                .where(AimbatPick.seismogram_id == unpicked)
                .where(AimbatPick.phase_name == loaded_phase.name)
            ).one()
        )
        create_snapshot(loaded_session, loaded_phase)
        loaded_phase = _refreshed(loaded_session, loaded_phase)
        assert loaded_phase.member_count == len(loaded_phase.seismogram_parameters)
        assert loaded_phase.picked_member_count == loaded_phase.member_count - 1
        assert loaded_phase.snapshot_count == 2


class TestSnapshotCounts:
    def test_reflect_flip_and_select(
        self, loaded_session: Session, loaded_phase: AimbatPhase
    ) -> None:
        to_flip, to_deselect = loaded_phase.seismogram_parameters[:2]
        to_flip.flip = True
        to_deselect.select = False
        snapshot = _refreshed(
            loaded_session, create_snapshot(loaded_session, loaded_phase)
        )
        total = len(snapshot.seismogram_parameters_snapshots)
        assert (
            snapshot.seismogram_count
            == total
            == len(loaded_phase.seismogram_parameters)
        )
        assert snapshot.flipped_seismogram_count == 1
        assert snapshot.selected_seismogram_count == total - 1
