"""Adding data sources to a project with `aimbat.core.add_data_to_project`.

The picks and the refusals of the phase model are tested against
`aimbat.actions` in `tests/integration/actions/test_data_import.py`.
"""

import json
import shutil
import uuid
from pathlib import Path

import pytest
from pandas import Timedelta, Timestamp
from project_db import count, first
from sqlalchemy.exc import NoResultFound
from sqlmodel import Session, select

from pysmo.classes import SAC

import aimbat
from aimbat.core import add_data_to_project, dump_data_table, get_data_for_event
from aimbat.io import DataType
from aimbat.models import (
    AimbatDataSource,
    AimbatEvent,
    AimbatSeismogram,
    AimbatSensor,
    AimbatStation,
)
from aimbat.utils import exception_message

_STATION_DATA: dict[str, str | float] = {
    "network_code": "IU",
    "station_code": "ANMO",
    "latitude": 34.9459,
    "longitude": -106.4572,
    "elevation": 1820.0,
}

_SENSOR_DATA: dict[str, object] = {
    "location_code": "00",
    "depth": 145.0,
    "elevation": 1675.0,
    "station": _STATION_DATA,
}

_EVENT_DATA: dict[str, str | float] = {
    "time": "2020-01-01T00:00:00Z",
    "latitude": 35.0,
    "longitude": -120.0,
    "depth": 10.0,
}


@pytest.fixture()
def station_json(tmp_path: Path) -> Path:
    path = tmp_path / "station.json"
    path.write_text(json.dumps(_SENSOR_DATA))
    return path


@pytest.fixture()
def event_json(tmp_path: Path) -> Path:
    path = tmp_path / "event.json"
    path.write_text(json.dumps(_EVENT_DATA))
    return path


class TestAddSac:
    def test_creates_sensor_event_seismogram_and_data_source(
        self, sac_file_good: Path, patched_session: Session
    ) -> None:
        report = add_data_to_project(patched_session, [sac_file_good], DataType.SAC)
        (source,) = report.sources
        assert source.sourcename == str(sac_file_good.resolve())
        seismogram = patched_session.get_one(AimbatSeismogram, source.seismogram_id)
        assert seismogram.sensor_id == source.sensor_id
        assert seismogram.station.id == source.station_id
        assert seismogram.event_id == source.event_id
        sac = SAC.from_file(sac_file_good)
        assert seismogram.channel == sac.channel
        assert seismogram.sensor.depth == sac.sensor.depth
        assert seismogram.datasource.sourcename == str(sac_file_good.resolve())

    def test_relative_path_is_stored_resolved(
        self,
        sac_file_good: Path,
        patched_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Regression test: a relative path was stored as given."""
        monkeypatch.chdir(sac_file_good.parent)
        report = add_data_to_project(
            patched_session, [Path(sac_file_good.name)], DataType.SAC
        )
        (source,) = report.sources
        assert source.sourcename == str(sac_file_good.resolve())

    def test_several_files(
        self, multi_event_data: list[Path], patched_session: Session
    ) -> None:
        add_data_to_project(patched_session, multi_event_data, DataType.SAC)
        assert count(patched_session, AimbatDataSource) == len(multi_event_data)
        assert count(patched_session, AimbatEvent) == 3

    def test_re_add_creates_nothing(
        self, sac_file_good: Path, patched_session: Session
    ) -> None:
        add_data_to_project(patched_session, [sac_file_good], DataType.SAC)
        report = add_data_to_project(patched_session, [sac_file_good], DataType.SAC)
        assert report.existing_seismogram_ids == {report.sources[0].seismogram_id}
        for model in (
            AimbatStation,
            AimbatSensor,
            AimbatEvent,
            AimbatSeismogram,
            AimbatDataSource,
        ):
            assert count(patched_session, model) == 1

    def test_dry_run_reports_and_stores_nothing(
        self, multi_event_data: list[Path], patched_session: Session
    ) -> None:
        report = add_data_to_project(
            patched_session, multi_event_data, DataType.SAC, dry_run=True
        )
        assert len(report.sources) == len(multi_event_data)
        assert not report.existing_seismogram_ids
        assert report.pick_changes
        assert count(patched_session, AimbatSeismogram) == 0

    def test_progress_is_reported_per_source(
        self, multi_event_data: list[Path], patched_session: Session
    ) -> None:
        progress: list[tuple[int, int]] = []
        add_data_to_project(
            patched_session,
            multi_event_data[:3],
            DataType.SAC,
            on_progress=lambda done, total: progress.append((done, total)),
        )
        assert progress == [(1, 3), (2, 3), (3, 3)]


class TestMissingAndInvalidSources:
    def test_missing_files_are_all_named(
        self, sac_file_good: Path, patched_session: Session, tmp_path: Path
    ) -> None:
        missing = [tmp_path / "a.sac", tmp_path / "b.sac"]
        with pytest.raises(FileNotFoundError) as excinfo:
            add_data_to_project(
                patched_session, [sac_file_good, *missing], DataType.SAC
            )
        assert all(str(path) in str(excinfo.value) for path in missing)
        assert count(patched_session, AimbatSeismogram) == 0

    def test_a_bad_source_names_itself_and_stores_nothing(
        self, sac_file_good: Path, patched_session: Session, tmp_path: Path
    ) -> None:
        bad = tmp_path / "bad.sac"
        bad.write_bytes(b"not a sac file")
        with pytest.raises(Exception) as excinfo:
            add_data_to_project(patched_session, [sac_file_good, bad], DataType.SAC)
        assert f"Data source: {bad}" in exception_message(excinfo.value)
        assert count(patched_session, AimbatSeismogram) == 0

    @pytest.mark.parametrize("override", ["sensor_id", "event_id"])
    def test_unknown_override_raises(
        self, sac_file_good: Path, patched_session: Session, override: str
    ) -> None:
        with pytest.raises(NoResultFound):
            add_data_to_project(
                patched_session,
                [sac_file_good],
                DataType.SAC,
                **{override: uuid.uuid4()},  # type: ignore[arg-type]
            )
        assert count(patched_session, AimbatSeismogram) == 0


class TestJsonSources:
    def test_sensor_only(self, station_json: Path, patched_session: Session) -> None:
        report = add_data_to_project(
            patched_session, [station_json], DataType.JSON_STATION
        )
        assert not report.sources
        station = patched_session.exec(select(AimbatStation)).one()
        assert {k: getattr(station, k) for k in _STATION_DATA} == _STATION_DATA
        sensor = patched_session.exec(select(AimbatSensor)).one()
        assert str(sensor.identity) == "IU.ANMO.00"
        assert (sensor.latitude, sensor.longitude) == (
            _STATION_DATA["latitude"],
            _STATION_DATA["longitude"],
        )
        assert (sensor.elevation, sensor.depth) == (1675.0, 145.0)
        assert count(patched_session, AimbatEvent) == 0

    def test_event_only(self, event_json: Path, patched_session: Session) -> None:
        add_data_to_project(patched_session, [event_json], DataType.JSON_EVENT)
        event = patched_session.exec(select(AimbatEvent)).one()
        assert event.time == Timestamp(_EVENT_DATA["time"])
        assert event.depth == _EVENT_DATA["depth"]
        assert count(patched_session, AimbatStation) == 0

    def test_sac_linked_to_a_json_sensor(
        self, station_json: Path, sac_file_good: Path, patched_session: Session
    ) -> None:
        add_data_to_project(patched_session, [station_json], DataType.JSON_STATION)
        sensor = patched_session.exec(select(AimbatSensor)).one()
        report = add_data_to_project(
            patched_session, [sac_file_good], DataType.SAC, sensor_id=sensor.id
        )
        assert report.sources[0].sensor_id == sensor.id
        assert count(patched_session, AimbatSensor) == 1
        assert count(patched_session, AimbatStation) == 1
        seismogram = patched_session.get_one(
            AimbatSeismogram, report.sources[0].seismogram_id
        )
        assert (
            seismogram.channel_code == SAC.from_file(sac_file_good).channel.channel_code
        )

    def test_sac_without_station_headers_linked_to_a_json_sensor(
        self,
        station_json: Path,
        sac_file_good: Path,
        patched_session: Session,
        tmp_path: Path,
    ) -> None:
        """Only `kcmpnm` is read when the sensor comes from `sensor_id`."""
        path = Path(shutil.copy(sac_file_good, tmp_path / "headerless.sac"))
        sac = SAC.from_file(path)
        channel_code = sac.native.kcmpnm
        for header in ("knetwk", "kstnm", "khole", "stla", "stlo", "stel"):
            setattr(sac.native, header, None)
        sac.write(path)
        add_data_to_project(patched_session, [station_json], DataType.JSON_STATION)
        sensor = patched_session.exec(select(AimbatSensor)).one()

        report = add_data_to_project(
            patched_session, [path], DataType.SAC, sensor_id=sensor.id
        )

        seismogram = patched_session.get_one(
            AimbatSeismogram, report.sources[0].seismogram_id
        )
        assert seismogram.sensor_id == sensor.id
        assert seismogram.channel_code == channel_code

    def test_sensor_without_coordinates_is_at_the_station(
        self, tmp_path: Path, patched_session: Session
    ) -> None:
        path = tmp_path / "station.json"
        path.write_text(json.dumps({"station": _STATION_DATA}))
        add_data_to_project(patched_session, [path], DataType.JSON_STATION)
        sensor = patched_session.exec(select(AimbatSensor)).one()
        assert str(sensor.identity) == "IU.ANMO."
        assert (sensor.latitude, sensor.longitude, sensor.elevation) == (
            _STATION_DATA["latitude"],
            _STATION_DATA["longitude"],
            _STATION_DATA["elevation"],
        )
        assert sensor.depth is None

    def test_data_type_without_a_sensor_creator_needs_a_sensor(
        self,
        station_json: Path,
        sac_file_good: Path,
        patched_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Without a sensor creator, `sensor_id` supplies the sensor."""
        from aimbat.io import _base

        add_data_to_project(patched_session, [station_json], DataType.JSON_STATION)
        sensor = patched_session.exec(select(AimbatSensor)).one()
        monkeypatch.delitem(_base._sensor_creators, DataType.SAC)
        monkeypatch.delitem(_base._source_records_readers, DataType.SAC)
        with pytest.raises(ValueError, match="does not support sensor creation"):
            add_data_to_project(patched_session, [sac_file_good], DataType.SAC)
        report = add_data_to_project(
            patched_session, [sac_file_good], DataType.SAC, sensor_id=sensor.id
        )
        assert report.sources[0].sensor_id == sensor.id

    def test_sac_linked_to_a_json_event(
        self, event_json: Path, sac_file_good: Path, patched_session: Session
    ) -> None:
        add_data_to_project(patched_session, [event_json], DataType.JSON_EVENT)
        event = patched_session.exec(select(AimbatEvent)).one()
        report = add_data_to_project(
            patched_session, [sac_file_good], DataType.SAC, event_id=event.id
        )
        assert report.sources[0].event_id == event.id
        assert count(patched_session, AimbatEvent) == 1


class TestNearDuplicateEvents:
    """A new origin time close to a stored one, per the duplicate settings."""

    @staticmethod
    def _shifted_copy(source: Path, tmp_path: Path, shift: float, name: str) -> Path:
        """A copy at another station, its event time shifted by `shift` seconds."""
        path = Path(shutil.copy(source, tmp_path / name))
        sac = SAC.from_file(path)
        sac.event.time = sac.event.time + Timedelta(seconds=shift)
        sac.native.kstnm = name.split(".")[0].upper()[:6]
        sac.write(path)
        return path

    @staticmethod
    def _seed_event(
        session: Session, time: Timestamp, like: Path | None = None
    ) -> AimbatEvent:
        """Store an event at `time`, at the location of the event in `like`."""
        location = (
            {"latitude": 35.0, "longitude": -120.0, "depth": 10.0}
            if like is None
            else {
                name: getattr(SAC.from_file(like).event, name)
                for name in ("latitude", "longitude", "depth")
            }
        )
        event = AimbatEvent.model_validate({"time": time, **location})
        session.add(event)
        session.flush()
        return event

    def test_within_tolerance_is_the_same_event(
        self, sac_file_good: Path, patched_session: Session, tmp_path: Path
    ) -> None:
        add_data_to_project(patched_session, [sac_file_good], DataType.SAC)
        stored = patched_session.exec(select(AimbatEvent)).one()
        near = self._shifted_copy(sac_file_good, tmp_path, 0.02, "near.sac")
        report = add_data_to_project(patched_session, [near], DataType.SAC)
        assert report.sources[0].event_id == stored.id
        assert count(patched_session, AimbatEvent) == 1

    def test_within_tolerance_in_one_batch(
        self, sac_file_good: Path, patched_session: Session, tmp_path: Path
    ) -> None:
        near = self._shifted_copy(sac_file_good, tmp_path, 0.02, "near.sac")
        report = add_data_to_project(
            patched_session, [sac_file_good, near], DataType.SAC
        )
        assert len({s.event_id for s in report.sources}) == 1

    @pytest.mark.parametrize("dry_run", [False, True])
    def test_ambiguous_gap_is_refused(
        self,
        sac_file_good: Path,
        patched_session: Session,
        tmp_path: Path,
        dry_run: bool,
    ) -> None:
        add_data_to_project(patched_session, [sac_file_good], DataType.SAC)
        ambiguous = self._shifted_copy(sac_file_good, tmp_path, 1.0, "gap.sac")
        with pytest.raises(ValueError, match="Event time conflict"):
            add_data_to_project(
                patched_session, [ambiguous], DataType.SAC, dry_run=dry_run
            )

    def test_beyond_raise_tolerance_is_another_event(
        self, sac_file_good: Path, patched_session: Session, tmp_path: Path
    ) -> None:
        add_data_to_project(patched_session, [sac_file_good], DataType.SAC)
        other = self._shifted_copy(sac_file_good, tmp_path, 3.0, "other.sac")
        add_data_to_project(patched_session, [other], DataType.SAC)
        assert count(patched_session, AimbatEvent) == 2

    def test_gap_exactly_at_raise_tolerance_is_another_event(
        self, event_json: Path, patched_session: Session
    ) -> None:
        """JSON keeps both times exact to the microsecond at the boundary."""
        time = Timestamp(_EVENT_DATA["time"])
        self._seed_event(
            patched_session, time + aimbat.settings.event_duplicate_raise_tolerance
        )
        add_data_to_project(patched_session, [event_json], DataType.JSON_EVENT)
        assert count(patched_session, AimbatEvent) == 2

    def test_closest_event_decides(
        self, sac_file_good: Path, patched_session: Session
    ) -> None:
        time = SAC.from_file(sac_file_good).event.time
        self._seed_event(patched_session, time - Timedelta(seconds=1), sac_file_good)
        close = self._seed_event(
            patched_session, time + Timedelta(seconds=0.04), sac_file_good
        )
        report = add_data_to_project(patched_session, [sac_file_good], DataType.SAC)
        assert report.sources[0].event_id == close.id

    @pytest.mark.parametrize("shift", [0.02, 1.0], ids=["tolerance", "ambiguous"])
    def test_strict_matches_exact_times_only(
        self,
        sac_file_good: Path,
        patched_session: Session,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        shift: float,
    ) -> None:
        monkeypatch.setattr(aimbat.settings, "event_duplicate_strict", True)
        add_data_to_project(patched_session, [sac_file_good], DataType.SAC)
        other = self._shifted_copy(sac_file_good, tmp_path, shift, "other.sac")
        add_data_to_project(patched_session, [other], DataType.SAC)
        assert count(patched_session, AimbatEvent) == 2


class TestDataSources:
    def test_by_event_and_dump(
        self, multi_event_data: list[Path], patched_session: Session
    ) -> None:
        add_data_to_project(patched_session, multi_event_data, DataType.SAC)
        event = first(patched_session, AimbatEvent)
        sources = get_data_for_event(patched_session, event.id)
        assert {s.seismogram.event_id for s in sources} == {event.id}
        assert len(dump_data_table(patched_session)) == len(multi_event_data)
        assert len(dump_data_table(patched_session, event.id)) == len(sources)


class TestSourceReadCount:
    """How often import parses each data source."""

    @pytest.fixture()
    def sac_reads(self, monkeypatch: pytest.MonkeyPatch) -> list[str]:
        reads: list[str] = []
        original = SAC.from_file

        def counting_from_file(filename: Path | str) -> SAC:
            reads.append(str(filename))
            return original(filename)

        monkeypatch.setattr(SAC, "from_file", staticmethod(counting_from_file))
        return reads

    def test_each_source_is_read_once(
        self,
        multi_event_data: list[Path],
        patched_session: Session,
        sac_reads: list[str],
    ) -> None:
        sac_reads.clear()
        add_data_to_project(patched_session, multi_event_data, DataType.SAC)
        assert sorted(sac_reads) == sorted(str(path) for path in multi_event_data)

    def test_a_source_in_the_project_is_read_again(
        self,
        multi_event_data: list[Path],
        patched_session: Session,
        sac_reads: list[str],
    ) -> None:
        add_data_to_project(patched_session, multi_event_data, DataType.SAC)
        sac_reads.clear()
        add_data_to_project(patched_session, multi_event_data, DataType.SAC)
        assert sorted(sac_reads) == sorted(str(path) for path in multi_event_data)
