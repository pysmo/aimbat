"""The count properties of events, phases and snapshots."""

import pytest
from sqlmodel import Session, select

from aimbat.core import add_phase
from aimbat.core._snapshot import create_snapshot
from aimbat.models import AimbatEvent, AimbatPhase, AimbatPick


@pytest.fixture
def event(loaded_session: Session) -> AimbatEvent:
    ev = loaded_session.exec(select(AimbatEvent)).first()
    assert ev is not None
    return ev


@pytest.fixture
def phase(loaded_session: Session, event: AimbatEvent) -> AimbatPhase:
    return add_phase(loaded_session, event.id, "P", "Z")


def _refreshed[T](session: Session, record: T) -> T:
    session.commit()
    session.refresh(record)
    return record


class TestEventCounts:
    def test_seismograms_stations_and_phases(
        self, loaded_session: Session, event: AimbatEvent, phase: AimbatPhase
    ) -> None:
        event = _refreshed(loaded_session, event)
        assert event.seismogram_count == len(event.seismograms)
        assert event.station_count == len({s.station_id for s in event.seismograms})
        assert event.phase_count == 1
        assert event.snapshot_count == 1


class TestPhaseCounts:
    def test_members_with_and_without_a_pick(
        self, loaded_session: Session, phase: AimbatPhase
    ) -> None:
        unpicked = phase.seismogram_parameters[0].seismogram_id
        loaded_session.delete(
            loaded_session.exec(
                select(AimbatPick)
                .where(AimbatPick.seismogram_id == unpicked)
                .where(AimbatPick.phase_name == phase.name)
            ).one()
        )
        create_snapshot(loaded_session, phase)
        phase = _refreshed(loaded_session, phase)
        assert phase.member_count == len(phase.seismogram_parameters)
        assert phase.picked_member_count == phase.member_count - 1
        assert phase.snapshot_count == 2


class TestSnapshotCounts:
    def test_reflect_flip_and_select(
        self, loaded_session: Session, phase: AimbatPhase
    ) -> None:
        to_flip, to_deselect = phase.seismogram_parameters[:2]
        to_flip.flip = True
        to_deselect.select = False
        snapshot = _refreshed(loaded_session, create_snapshot(loaded_session, phase))
        total = len(snapshot.seismogram_parameters_snapshots)
        assert snapshot.seismogram_count == total == len(phase.seismogram_parameters)
        assert snapshot.flipped_seismogram_count == 1
        assert snapshot.selected_seismogram_count == total - 1
