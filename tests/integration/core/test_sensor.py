"""Deleting and dumping sensors with `aimbat.core`."""

import uuid

import pytest
from project_db import count, first
from sqlalchemy.exc import NoResultFound
from sqlmodel import Session, select

from aimbat.core import delete_sensor, delete_station, dump_sensor_table
from aimbat.models import AimbatEvent, AimbatSeismogram, AimbatSensor, AimbatStation


class TestDeleteSensor:
    def test_deletes_its_seismograms_and_keeps_the_station(
        self, loaded_session: Session
    ) -> None:
        sensor = first(loaded_session, AimbatSensor)
        sensor_id, station_id = sensor.id, sensor.station_id
        doomed = {s.id for s in sensor.seismograms}
        assert doomed

        delete_sensor(loaded_session, sensor_id)

        assert loaded_session.get(AimbatSensor, sensor_id) is None
        assert loaded_session.get(AimbatStation, station_id) is not None
        remaining = set(loaded_session.exec(select(AimbatSeismogram.id)).all())
        assert not doomed & remaining

    def test_unknown_id(self, loaded_session: Session) -> None:
        with pytest.raises(NoResultFound):
            delete_sensor(loaded_session, uuid.uuid4())

    def test_station_delete_deletes_its_sensors(self, loaded_session: Session) -> None:
        station = first(loaded_session, AimbatStation)
        station_id = station.id
        before = count(loaded_session, AimbatSensor)
        sensors = len(station.sensors)
        assert sensors

        delete_station(loaded_session, station_id)

        assert count(loaded_session, AimbatSensor) == before - sensors
        assert count(loaded_session, AimbatSensor, station_id=station_id) == 0


class TestDumpSensorTable:
    def test_one_entry_per_sensor(self, loaded_session: Session) -> None:
        assert len(dump_sensor_table(loaded_session)) == count(
            loaded_session, AimbatSensor
        )

    def test_event_filter(self, loaded_session: Session) -> None:
        event = first(loaded_session, AimbatEvent)
        sensor_ids = {s.sensor_id for s in event.seismograms}
        result = dump_sensor_table(loaded_session, event_id=event.id)
        assert {uuid.UUID(d["id"]) for d in result} == sensor_ids

    def test_station_filter(self, loaded_session: Session) -> None:
        station = first(loaded_session, AimbatStation)
        result = dump_sensor_table(loaded_session, station_id=station.id)
        assert {uuid.UUID(d["id"]) for d in result} == {s.id for s in station.sensors}

    def test_read_model_labels_the_sensor(self, loaded_session: Session) -> None:
        rows = dump_sensor_table(loaded_session, from_read_model=True)
        for row in rows:
            sensor = loaded_session.get_one(AimbatSensor, uuid.UUID(row["id"]))
            assert row["sensor"] == str(sensor.identity)
            assert row["seismogram_count"] == len(sensor.seismograms)
