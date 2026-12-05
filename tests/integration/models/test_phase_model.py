"""Keys, cascades and validated fields of the phase model."""

import uuid
from typing import Any

import pytest
from pandas import Timestamp
from project_db import (
    T0,
    count,
    first,
    make_event,
    make_member,
    make_phase,
    make_pick,
    make_seismogram,
    make_sensor,
    make_station,
)
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from aimbat.models import (
    AimbatDataSource,
    AimbatPhase,
    AimbatPhaseParameters,
    AimbatPhaseParametersSnapshot,
    AimbatPhaseQuality,
    AimbatPhaseQualitySnapshot,
    AimbatPick,
    AimbatSeismogram,
    AimbatSeismogramParameters,
    AimbatSeismogramParametersSnapshot,
    AimbatSeismogramQuality,
    AimbatSeismogramQualitySnapshot,
    AimbatSensor,
    AimbatSnapshot,
    AimbatStation,
)


def _snapshot(
    session: Session, phase: AimbatPhase, seis: AimbatSeismogram
) -> AimbatSnapshot:
    snap = AimbatSnapshot(phase_id=phase.id, sequence=1)
    snap.phase_parameters_snapshot = AimbatPhaseParametersSnapshot()
    snap.phase_quality_snapshot = AimbatPhaseQualitySnapshot(mccc_fingerprint="m")
    snap.seismogram_parameters_snapshots = [
        AimbatSeismogramParametersSnapshot(seismogram_id=seis.id)
    ]
    snap.seismogram_quality_snapshots = [
        AimbatSeismogramQualitySnapshot(
            seismogram_id=seis.id, iccs_cc=0.9, iccs_fingerprint="i"
        )
    ]
    session.add(snap)
    session.flush()
    return snap


class TestUniqueKeys:
    """The schema refuses a second record for each key."""

    def test_phase_per_event_name_and_component(self, session: Session) -> None:
        ev = make_event(session)
        make_phase(session, ev, "SKS", "Q")
        make_phase(session, ev, "SKS", "T")
        with pytest.raises(IntegrityError):
            make_phase(session, ev, "SKS", "T")

    def test_pick_per_seismogram_and_phase_name(self, session: Session) -> None:
        seis = make_seismogram(session, make_event(session))
        make_pick(session, seis, "P")
        make_pick(session, seis, "pP")
        with pytest.raises(IntegrityError):
            make_pick(session, seis, "P")

    def test_seismogram_parameters_per_phase_and_seismogram(
        self, session: Session
    ) -> None:
        ev = make_event(session)
        seis = make_seismogram(session, ev)
        phase = make_phase(session, ev)
        make_member(session, phase, seis)
        with pytest.raises(IntegrityError):
            make_member(session, phase, seis)

    def test_one_seismogram_parameters_per_phase_for_two_phases(
        self, session: Session
    ) -> None:
        ev = make_event(session)
        seis = make_seismogram(session, ev)
        make_member(session, make_phase(session, ev, "P"), seis)
        make_member(session, make_phase(session, ev, "pP"), seis)
        assert count(session, AimbatSeismogramParameters) == 2

    def test_station_per_codes(self, session: Session) -> None:
        make_station(session)
        session.add(
            AimbatStation(
                network_code="XX", station_code="AAK", latitude=0.0, longitude=0.0
            )
        )
        with pytest.raises(IntegrityError):
            session.flush()

    def test_sensor_per_station_and_location_code(self, session: Session) -> None:
        sensor = make_sensor(session)
        make_sensor(session, location="00")
        session.add(
            AimbatSensor(
                station_id=sensor.station_id,
                location_code="",
                latitude=0.0,
                longitude=0.0,
            )
        )
        with pytest.raises(IntegrityError):
            session.flush()

    def test_seismogram_per_sensor_event_and_channel(self, session: Session) -> None:
        ev, sensor = make_event(session), make_sensor(session)
        make_seismogram(session, ev, channel="BHZ", sensor=sensor)
        make_seismogram(session, ev, channel="BHN", sensor=sensor)
        with pytest.raises(IntegrityError):
            make_seismogram(session, ev, channel="BHZ", sensor=sensor)

    def test_event_per_time(self, session: Session) -> None:
        make_event(session)
        with pytest.raises(IntegrityError):
            make_event(session)

    def test_one_data_source_per_seismogram(self, session: Session) -> None:
        seis = make_seismogram(session, make_event(session))
        session.add(AimbatDataSource(sourcename="a.sac", seismogram_id=seis.id))
        session.flush()
        session.add(AimbatDataSource(sourcename="b.sac", seismogram_id=seis.id))
        with pytest.raises(IntegrityError):
            session.flush()

    def test_one_quality_per_seismogram_parameters(self, session: Session) -> None:
        ev = make_event(session)
        params = make_member(
            session, make_phase(session, ev), make_seismogram(session, ev)
        )
        session.add(AimbatSeismogramQuality(seismogram_parameters_id=params.id))
        with pytest.raises(IntegrityError):
            session.flush()

    @pytest.mark.parametrize("model", [AimbatPhaseParameters, AimbatPhaseQuality])
    def test_one_per_phase(
        self, session: Session, model: type[AimbatPhaseParameters | AimbatPhaseQuality]
    ) -> None:
        phase = make_phase(session, make_event(session))
        session.add(model(phase_id=phase.id))
        with pytest.raises(IntegrityError):
            session.flush()

    @pytest.mark.parametrize(
        "model", [AimbatPhaseParametersSnapshot, AimbatPhaseQualitySnapshot]
    )
    def test_one_frozen_phase_copy_per_snapshot(
        self,
        session: Session,
        model: type[AimbatPhaseParametersSnapshot | AimbatPhaseQualitySnapshot],
    ) -> None:
        ev = make_event(session)
        snap = _snapshot(session, make_phase(session, ev), make_seismogram(session, ev))
        session.add(model(snapshot_id=snap.id))
        with pytest.raises(IntegrityError):
            session.flush()

    @pytest.mark.parametrize(
        "model",
        [AimbatSeismogramParametersSnapshot, AimbatSeismogramQualitySnapshot],
    )
    def test_one_frozen_seismogram_copy_per_snapshot(
        self,
        session: Session,
        model: type[
            AimbatSeismogramParametersSnapshot | AimbatSeismogramQualitySnapshot
        ],
    ) -> None:
        ev = make_event(session)
        seis = make_seismogram(session, ev)
        snap = _snapshot(session, make_phase(session, ev), seis)
        session.add(model(snapshot_id=snap.id, seismogram_id=seis.id))
        with pytest.raises(IntegrityError):
            session.flush()

    def test_snapshot_sequence_per_phase(self, session: Session) -> None:
        phase = make_phase(session, make_event(session))
        session.add(AimbatSnapshot(phase_id=phase.id, sequence=1))
        session.flush()
        session.add(AimbatSnapshot(phase_id=phase.id, sequence=1))
        with pytest.raises(IntegrityError):
            session.flush()


class TestCascades:
    """Deleting a record deletes what depends on it, and nothing else."""

    @pytest.fixture
    def project(self, session: Session) -> dict[str, Any]:
        ev = make_event(session)
        seis = make_seismogram(session, ev)
        session.add(AimbatDataSource(sourcename="a.sac", seismogram_id=seis.id))
        phase = make_phase(session, ev)
        params = make_member(session, phase, seis)
        pick = make_pick(session, seis)
        snap = _snapshot(session, phase, seis)
        session.commit()
        return {
            "event": ev.id,
            "seismogram": seis.id,
            "phase": phase.id,
            "params": params.id,
            "pick": pick.id,
            "snapshot": snap.id,
        }

    def test_station_delete_deletes_sensors_and_seismograms(
        self, session: Session, project: dict[str, Any]
    ) -> None:
        session.delete(first(session, AimbatStation))
        session.commit()
        for model in (AimbatSensor, AimbatSeismogram, AimbatPick, AimbatDataSource):
            assert count(session, model) == 0, model.__name__
        assert count(session, AimbatSnapshot) == 1

    def test_sensor_delete_keeps_the_station(
        self, session: Session, project: dict[str, Any]
    ) -> None:
        session.delete(first(session, AimbatSensor))
        session.commit()
        assert count(session, AimbatSeismogram) == 0
        assert count(session, AimbatStation) == 1

    def test_phase_delete_keeps_picks(
        self, session: Session, project: dict[str, Any]
    ) -> None:
        session.delete(session.get_one(AimbatPhase, project["phase"]))
        session.commit()
        for model in (
            AimbatPhaseParameters,
            AimbatPhaseQuality,
            AimbatSeismogramParameters,
            AimbatSeismogramQuality,
            AimbatSnapshot,
            AimbatPhaseParametersSnapshot,
            AimbatPhaseQualitySnapshot,
            AimbatSeismogramParametersSnapshot,
            AimbatSeismogramQualitySnapshot,
        ):
            assert count(session, model) == 0, model.__name__
        assert count(session, AimbatPick) == 1
        assert count(session, AimbatSeismogram) == 1

    def test_pick_delete_keeps_seismogram_parameters(
        self, session: Session, project: dict[str, Any]
    ) -> None:
        session.delete(session.get_one(AimbatPick, project["pick"]))
        session.commit()
        assert count(session, AimbatSeismogramParameters) == 1
        assert count(session, AimbatSeismogramQuality) == 1

    def test_seismogram_delete_removes_picks_parameters_and_data_source(
        self, session: Session, project: dict[str, Any]
    ) -> None:
        session.delete(session.get_one(AimbatSeismogram, project["seismogram"]))
        session.commit()
        for model in (
            AimbatPick,
            AimbatSeismogramParameters,
            AimbatSeismogramQuality,
            AimbatDataSource,
        ):
            assert count(session, model) == 0, model.__name__
        assert count(session, AimbatPhase) == 1

    def test_seismogram_delete_keeps_frozen_copies(
        self, session: Session, project: dict[str, Any]
    ) -> None:
        session.delete(session.get_one(AimbatSeismogram, project["seismogram"]))
        session.commit()
        frozen = session.exec(select(AimbatSeismogramParametersSnapshot)).one()
        assert frozen.seismogram_id == project["seismogram"]
        assert count(session, AimbatSeismogramQualitySnapshot) == 1

    def test_event_delete_in_the_database(
        self, session: Session, project: dict[str, Any]
    ) -> None:
        session.execute(
            text("DELETE FROM aimbatevent WHERE id = :id"),
            {"id": project["event"].hex},
        )
        session.commit()
        for model in (
            AimbatPhase,
            AimbatPhaseParameters,
            AimbatPhaseQuality,
            AimbatSeismogram,
            AimbatDataSource,
            AimbatPick,
            AimbatSeismogramParameters,
            AimbatSeismogramQuality,
            AimbatSnapshot,
            AimbatPhaseParametersSnapshot,
            AimbatPhaseQualitySnapshot,
            AimbatSeismogramParametersSnapshot,
            AimbatSeismogramQualitySnapshot,
        ):
            assert count(session, model) == 0, model.__name__

    def test_snapshot_delete_removes_frozen_copies(
        self, session: Session, project: dict[str, Any]
    ) -> None:
        session.delete(session.get_one(AimbatSnapshot, project["snapshot"]))
        session.commit()
        for model in (
            AimbatPhaseParametersSnapshot,
            AimbatPhaseQualitySnapshot,
            AimbatSeismogramParametersSnapshot,
            AimbatSeismogramQualitySnapshot,
        ):
            assert count(session, model) == 0, model.__name__
        assert count(session, AimbatSeismogramParameters) == 1


class TestFrozenFingerprints:
    """Frozen quality keeps the fingerprints it was stored with."""

    def test_fingerprints_round_trip(self, session: Session) -> None:
        ev = make_event(session)
        seis = make_seismogram(session, ev)
        _snapshot(session, make_phase(session, ev), seis)
        session.commit()
        session.expire_all()
        assert session.exec(select(AimbatPhaseQualitySnapshot)).one().mccc_fingerprint
        frozen = session.exec(select(AimbatSeismogramQualitySnapshot)).one()
        assert frozen.iccs_fingerprint == "i"


class TestValidatedFields:
    """Fields of the phase model are validated by `model_validate`."""

    @pytest.mark.parametrize("name", ["", "P P", " P", "P\t", "x" * 33])
    def test_bad_phase_name(self, name: str) -> None:
        with pytest.raises(ValidationError):
            AimbatPhase.model_validate(
                {"event_id": uuid.uuid4(), "name": name, "component": "Z"}
            )
        with pytest.raises(ValidationError):
            AimbatPick.model_validate(
                {"seismogram_id": uuid.uuid4(), "phase_name": name, "time": T0}
            )

    @pytest.mark.parametrize("component", ["", "z", "ZZ", "-", "é"])
    def test_bad_component(self, component: str) -> None:
        with pytest.raises(ValidationError):
            AimbatPhase.model_validate(
                {"event_id": uuid.uuid4(), "name": "P", "component": component}
            )

    @pytest.mark.parametrize("channel", ["", "BH", "BHZZ", "bhz", "BH-"])
    def test_bad_channel_code(self, channel: str) -> None:
        with pytest.raises(ValidationError):
            AimbatSeismogram.model_validate(
                {"begin_time": T0, "delta": 0.1, "channel_code": channel}
            )

    def test_naive_pick_time(self) -> None:
        with pytest.raises(ValidationError):
            AimbatPick.model_validate(
                {
                    "seismogram_id": uuid.uuid4(),
                    "phase_name": "P",
                    "time": Timestamp("2020-01-01"),
                }
            )

    @pytest.mark.parametrize(("channel", "component"), [("BHZ", "Z"), ("BH1", "1")])
    def test_seismogram_component(
        self, session: Session, channel: str, component: str
    ) -> None:
        seismogram = make_seismogram(session, make_event(session), channel=channel)
        assert seismogram.component == component
        found = session.exec(
            select(AimbatSeismogram.id).where(AimbatSeismogram.component == component)
        ).all()
        assert found == [seismogram.id]
