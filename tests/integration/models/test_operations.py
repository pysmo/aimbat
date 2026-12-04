"""The count properties of events, stations, sensors, phases and snapshots."""

import pytest
from project_db import first
from sqlalchemy import Engine
from sqlmodel import Session, select

from aimbat.core._snapshot import create_snapshot
from aimbat.models import (
    AimbatEvent,
    AimbatPhase,
    AimbatPick,
    AimbatSeismogram,
    AimbatSensor,
    AimbatStation,
)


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
        assert event.station_count == len({s.station.id for s in event.seismograms})
        assert event.phase_count == 1
        assert event.snapshot_count == 1


class TestUpwardRelationships:
    def test_channel_and_station_after_the_session_closes(
        self, loaded_engine: Engine
    ) -> None:
        """The sensor and station are loaded with the seismogram."""
        with Session(loaded_engine) as session:
            seismogram = first(session, AimbatSeismogram)
        assert str(seismogram.channel).count(".") == 3
        assert seismogram.station.identity == seismogram.channel.sensor.station


class TestStationAndSensorCounts:
    def test_counts_match_the_seismograms(self, loaded_session: Session) -> None:
        for station in loaded_session.exec(select(AimbatStation)).all():
            seismograms = station.seismograms
            assert station.sensor_count == len(station.sensors)
            assert station.seismogram_count == len(seismograms)
            assert station.event_count == len({s.event_id for s in seismograms})
        for sensor in loaded_session.exec(select(AimbatSensor)).all():
            seismograms = sensor.seismograms
            assert sensor.seismogram_count == len(seismograms)
            assert sensor.event_count == len({s.event_id for s in seismograms})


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
