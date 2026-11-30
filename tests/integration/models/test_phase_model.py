"""Keys, cascades and validated fields of the phase model.

The fixtures here build their own database from the models, so the module
does not depend on `aimbat.core`.
"""

import uuid
from collections.abc import Generator
from typing import Any

import pytest
from pandas import Timedelta, Timestamp
from pydantic import ValidationError
from sqlalchemy import Engine, event, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, SQLModel, create_engine, select

from aimbat.models import (
    AimbatDataSource,
    AimbatEvent,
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
    AimbatSnapshot,
    AimbatStation,
)

T0 = Timestamp("2020-01-01T00:00:00", tz="UTC")


@pytest.fixture
def db() -> Generator[Engine]:
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _foreign_keys_on(dbapi_connection: Any, _: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    SQLModel.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def session(db: Engine) -> Generator[Session]:
    with Session(db) as session:
        yield session


def _event(session: Session, time: Timestamp = T0) -> AimbatEvent:
    ev = AimbatEvent(time=time, latitude=0.0, longitude=0.0)
    session.add(ev)
    session.flush()
    return ev


def _station(
    session: Session, channel: str = "BHZ", name: str = "AAK", location: str = ""
) -> AimbatStation:
    st = AimbatStation(
        name=name,
        network="XX",
        location=location,
        channel=channel,
        latitude=0.0,
        longitude=0.0,
    )
    session.add(st)
    session.flush()
    return st


def _seismogram(
    session: Session, ev: AimbatEvent, st: AimbatStation
) -> AimbatSeismogram:
    seis = AimbatSeismogram(
        begin_time=T0, delta=Timedelta(seconds=0.1), event_id=ev.id, station_id=st.id
    )
    session.add(seis)
    session.flush()
    return seis


def _phase(
    session: Session, ev: AimbatEvent, name: str = "P", component: str = "Z"
) -> AimbatPhase:
    phase = AimbatPhase(event_id=ev.id, name=name, component=component)
    phase.parameters = AimbatPhaseParameters()
    phase.quality = AimbatPhaseQuality()
    session.add(phase)
    session.flush()
    return phase


def _member(
    session: Session, phase: AimbatPhase, seis: AimbatSeismogram
) -> AimbatSeismogramParameters:
    params = AimbatSeismogramParameters(phase_id=phase.id, seismogram_id=seis.id)
    params.quality = AimbatSeismogramQuality(iccs_cc=0.9)
    session.add(params)
    session.flush()
    return params


def _pick(
    session: Session, seis: AimbatSeismogram, phase_name: str = "P"
) -> AimbatPick:
    pick = AimbatPick(
        seismogram_id=seis.id, phase_name=phase_name, time=T0 + Timedelta(seconds=60)
    )
    session.add(pick)
    session.flush()
    return pick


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


def _count(session: Session, model: type[SQLModel]) -> int:
    return len(session.exec(select(model)).all())


class TestUniqueKeys:
    """The schema refuses a second record for each key."""

    def test_phase_per_event_name_and_component(self, session: Session) -> None:
        ev = _event(session)
        _phase(session, ev, "SKS", "Q")
        _phase(session, ev, "SKS", "T")
        with pytest.raises(IntegrityError):
            _phase(session, ev, "SKS", "T")

    def test_pick_per_seismogram_and_phase_name(self, session: Session) -> None:
        seis = _seismogram(session, _event(session), _station(session))
        _pick(session, seis, "P")
        _pick(session, seis, "pP")
        with pytest.raises(IntegrityError):
            _pick(session, seis, "P")

    def test_seismogram_parameters_per_phase_and_seismogram(
        self, session: Session
    ) -> None:
        ev = _event(session)
        seis = _seismogram(session, ev, _station(session))
        phase = _phase(session, ev)
        _member(session, phase, seis)
        with pytest.raises(IntegrityError):
            _member(session, phase, seis)

    def test_one_seismogram_parameters_per_phase_for_two_phases(
        self, session: Session
    ) -> None:
        ev = _event(session)
        seis = _seismogram(session, ev, _station(session))
        _member(session, _phase(session, ev, "P"), seis)
        _member(session, _phase(session, ev, "pP"), seis)
        assert _count(session, AimbatSeismogramParameters) == 2

    def test_station_per_codes(self, session: Session) -> None:
        _station(session, "BHZ")
        _station(session, "BHZ", location="00")
        with pytest.raises(IntegrityError):
            _station(session, "BHZ")

    def test_seismogram_per_event_and_station(self, session: Session) -> None:
        ev, st = _event(session), _station(session)
        _seismogram(session, ev, st)
        with pytest.raises(IntegrityError):
            _seismogram(session, ev, st)

    def test_event_per_time(self, session: Session) -> None:
        _event(session)
        with pytest.raises(IntegrityError):
            _event(session)

    def test_one_data_source_per_seismogram(self, session: Session) -> None:
        seis = _seismogram(session, _event(session), _station(session))
        session.add(AimbatDataSource(sourcename="a.sac", seismogram_id=seis.id))
        session.flush()
        session.add(AimbatDataSource(sourcename="b.sac", seismogram_id=seis.id))
        with pytest.raises(IntegrityError):
            session.flush()

    def test_one_quality_per_seismogram_parameters(self, session: Session) -> None:
        ev = _event(session)
        params = _member(
            session, _phase(session, ev), _seismogram(session, ev, _station(session))
        )
        session.add(AimbatSeismogramQuality(seismogram_parameters_id=params.id))
        with pytest.raises(IntegrityError):
            session.flush()

    @pytest.mark.parametrize("model", [AimbatPhaseParameters, AimbatPhaseQuality])
    def test_one_per_phase(
        self, session: Session, model: type[AimbatPhaseParameters | AimbatPhaseQuality]
    ) -> None:
        phase = _phase(session, _event(session))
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
        ev = _event(session)
        snap = _snapshot(
            session, _phase(session, ev), _seismogram(session, ev, _station(session))
        )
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
        ev = _event(session)
        seis = _seismogram(session, ev, _station(session))
        snap = _snapshot(session, _phase(session, ev), seis)
        session.add(model(snapshot_id=snap.id, seismogram_id=seis.id))
        with pytest.raises(IntegrityError):
            session.flush()

    def test_snapshot_sequence_per_phase(self, session: Session) -> None:
        phase = _phase(session, _event(session))
        session.add(AimbatSnapshot(phase_id=phase.id, sequence=1))
        session.flush()
        session.add(AimbatSnapshot(phase_id=phase.id, sequence=1))
        with pytest.raises(IntegrityError):
            session.flush()


class TestCascades:
    """Deleting a record deletes what depends on it, and nothing else."""

    @pytest.fixture
    def project(self, session: Session) -> dict[str, Any]:
        ev = _event(session)
        seis = _seismogram(session, ev, _station(session))
        session.add(AimbatDataSource(sourcename="a.sac", seismogram_id=seis.id))
        phase = _phase(session, ev)
        params = _member(session, phase, seis)
        pick = _pick(session, seis)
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
            assert _count(session, model) == 0, model.__name__
        assert _count(session, AimbatPick) == 1
        assert _count(session, AimbatSeismogram) == 1

    def test_pick_delete_keeps_seismogram_parameters(
        self, session: Session, project: dict[str, Any]
    ) -> None:
        session.delete(session.get_one(AimbatPick, project["pick"]))
        session.commit()
        assert _count(session, AimbatSeismogramParameters) == 1
        assert _count(session, AimbatSeismogramQuality) == 1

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
            assert _count(session, model) == 0, model.__name__
        assert _count(session, AimbatPhase) == 1

    def test_seismogram_delete_keeps_frozen_copies(
        self, session: Session, project: dict[str, Any]
    ) -> None:
        session.delete(session.get_one(AimbatSeismogram, project["seismogram"]))
        session.commit()
        frozen = session.exec(select(AimbatSeismogramParametersSnapshot)).one()
        assert frozen.seismogram_id == project["seismogram"]
        assert _count(session, AimbatSeismogramQualitySnapshot) == 1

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
            assert _count(session, model) == 0, model.__name__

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
            assert _count(session, model) == 0, model.__name__
        assert _count(session, AimbatSeismogramParameters) == 1


class TestFrozenFingerprints:
    """Frozen quality keeps the fingerprints it was stored with."""

    def test_fingerprints_round_trip(self, session: Session) -> None:
        ev = _event(session)
        seis = _seismogram(session, ev, _station(session))
        _snapshot(session, _phase(session, ev), seis)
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
            AimbatStation.model_validate(
                {
                    "name": "AAK",
                    "network": "XX",
                    "location": "",
                    "channel": channel,
                    "latitude": 0.0,
                    "longitude": 0.0,
                }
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
    def test_station_component(self, channel: str, component: str) -> None:
        station = AimbatStation.model_validate(
            {
                "name": "AAK",
                "network": "XX",
                "location": "",
                "channel": channel,
                "latitude": 0.0,
                "longitude": 0.0,
            }
        )
        assert station.component == component
