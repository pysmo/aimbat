"""Unit tests for aimbat.io.json."""

import json
from pathlib import Path

import pytest
from pandas import Timestamp
from pydantic import ValidationError

from pysmo.lib.identities import ChannelIdentity

from aimbat.io.json import (
    create_event_from_json,
    create_sensor_from_json,
    read_picks_from_json,
)
from aimbat.models import AimbatEvent, AimbatSensor

_STATION_DATA: dict[str, str | float] = {
    "network_code": "IU",
    "station_code": "ANMO",
    "latitude": 34.9459,
    "longitude": -106.4572,
    "elevation": 1820.0,
}

_SENSOR_DATA: dict[str, object] = {
    "location_code": "00",
    "latitude": 34.9460,
    "longitude": -106.4573,
    "elevation": 1675.0,
    "depth": 145.0,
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
    """Path to a temporary JSON file containing a sensor with its station.

    Args:
        tmp_path: The pytest tmp_path fixture.

    Returns:
        Path to the JSON station file.
    """
    path = tmp_path / "station.json"
    path.write_text(json.dumps(_SENSOR_DATA))
    return path


@pytest.fixture()
def event_json(tmp_path: Path) -> Path:
    """Path to a temporary JSON file containing an event record.

    Args:
        tmp_path: The pytest tmp_path fixture.

    Returns:
        Path to the JSON event file.
    """
    path = tmp_path / "event.json"
    path.write_text(json.dumps(_EVENT_DATA))
    return path


# ===================================================================
# create_sensor_from_json
# ===================================================================


class TestCreateSensorFromJson:
    """Tests for create_sensor_from_json."""

    def test_returns_aimbat_sensor(self, station_json: Path) -> None:
        """Verifies that the function returns an AimbatSensor instance.

        Args:
            station_json: Path to a valid JSON station file.
        """
        sensor = create_sensor_from_json(station_json)
        assert isinstance(sensor, AimbatSensor)

    def test_fields_match_json(self, station_json: Path) -> None:
        """Verifies that sensor and station fields match the JSON values.

        Args:
            station_json: Path to a valid JSON station file.
        """
        sensor = create_sensor_from_json(station_json)
        assert str(sensor.identity) == "IU.ANMO.00"
        for name in ("latitude", "longitude", "elevation", "depth"):
            assert getattr(sensor, name) == _SENSOR_DATA[name]
        for name, value in _STATION_DATA.items():
            assert getattr(sensor.station, name) == value

    def test_omitted_coordinates_are_the_station(self, tmp_path: Path) -> None:
        """A sensor given without coordinates is at the station."""
        path = tmp_path / "station.json"
        path.write_text(json.dumps({"location_code": "--", "station": _STATION_DATA}))
        sensor = create_sensor_from_json(path)
        assert sensor.location_code == ""
        assert (sensor.latitude, sensor.longitude, sensor.elevation) == (
            _STATION_DATA["latitude"],
            _STATION_DATA["longitude"],
            _STATION_DATA["elevation"],
        )
        assert sensor.depth is None

    def test_missing_required_field_raises(self, tmp_path: Path) -> None:
        """Verifies that a JSON file missing required fields raises ValidationError.

        Args:
            tmp_path: Temporary directory path.
        """
        path = tmp_path / "bad_station.json"
        path.write_text(json.dumps({"station": {"station_code": "ANMO"}}))
        with pytest.raises(ValidationError):
            create_sensor_from_json(path)

    @pytest.mark.parametrize("given", ["latitude", "longitude"])
    def test_half_a_location_raises(self, tmp_path: Path, given: str) -> None:
        """A latitude without its longitude, or the other way round, is refused."""
        path = tmp_path / "station.json"
        path.write_text(
            json.dumps({given: 35.0, "station": _STATION_DATA}), encoding="utf-8"
        )
        with pytest.raises(ValidationError, match="given together"):
            create_sensor_from_json(path)

    @pytest.mark.parametrize("field", ["network_code", "station_code"])
    @pytest.mark.parametrize("code", ["", "  "])
    def test_blank_code_raises(self, tmp_path: Path, field: str, code: str) -> None:
        path = tmp_path / "station.json"
        station = {**_STATION_DATA, field: code}
        path.write_text(json.dumps({"station": station}), encoding="utf-8")
        with pytest.raises(ValidationError, match=field):
            create_sensor_from_json(path)

    def test_unknown_field_raises(self, tmp_path: Path) -> None:
        """A field from the flat format of earlier versions is refused."""
        path = tmp_path / "old_station.json"
        path.write_text(json.dumps({**_SENSOR_DATA, "channel": "BHZ"}))
        with pytest.raises(ValidationError):
            create_sensor_from_json(path)

    def test_nonexistent_file_raises(self, tmp_path: Path) -> None:
        """Verifies that reading from a non-existent file raises FileNotFoundError.

        Args:
            tmp_path: Temporary directory path.
        """
        with pytest.raises(FileNotFoundError):
            create_sensor_from_json(tmp_path / "missing.json")

    def test_malformed_json_names_the_file(self, tmp_path: Path) -> None:
        """A parse error is wrapped with the offending path, not raised raw."""
        path = tmp_path / "broken.json"
        path.write_text("{not json")
        with pytest.raises(ValueError, match="broken.json is not valid JSON"):
            create_sensor_from_json(path)

    def test_utf8_content_is_read(self, tmp_path: Path) -> None:
        """Non-ASCII station codes round-trip regardless of platform encoding."""
        path = tmp_path / "utf8_station.json"
        station = {**_STATION_DATA, "station_code": "ÑOÑÓ"}
        path.write_text(
            json.dumps({**_SENSOR_DATA, "station": station}), encoding="utf-8"
        )
        assert create_sensor_from_json(path).station.station_code == "ÑOÑÓ"


# ===================================================================
# create_event_from_json
# ===================================================================


class TestCreateEventFromJson:
    """Tests for create_event_from_json."""

    def test_returns_aimbat_event(self, event_json: Path) -> None:
        """Verifies that the function returns an AimbatEvent instance.

        Args:
            event_json: Path to a valid JSON event file.
        """
        event = create_event_from_json(event_json)
        assert isinstance(event, AimbatEvent)

    def test_fields_match_json(self, event_json: Path) -> None:
        """Verifies that event fields match the JSON values.

        Args:
            event_json: Path to a valid JSON event file.
        """
        event = create_event_from_json(event_json)
        assert event.time == Timestamp("2020-01-01T00:00:00Z")
        assert event.latitude == _EVENT_DATA["latitude"]
        assert event.longitude == _EVENT_DATA["longitude"]
        assert event.depth == _EVENT_DATA["depth"]

    def test_missing_required_field_raises(self, tmp_path: Path) -> None:
        """Verifies that a JSON file missing required fields raises ValidationError.

        Args:
            tmp_path: Temporary directory path.
        """
        path = tmp_path / "bad_event.json"
        path.write_text(json.dumps({"latitude": 35.0}))
        with pytest.raises(ValidationError):
            create_event_from_json(path)

    def test_nonexistent_file_raises(self, tmp_path: Path) -> None:
        """Verifies that reading from a non-existent file raises FileNotFoundError.

        Args:
            tmp_path: Temporary directory path.
        """
        with pytest.raises(FileNotFoundError):
            create_event_from_json(tmp_path / "missing.json")


_PICK_DATA: dict[str, str] = {
    "network_code": "IU",
    "station_code": "ANMO",
    "location_code": "00",
    "channel_code": "BHZ",
    "event_time": "2020-01-01T00:00:00Z",
    "phase": "P",
    "time": "2020-01-01T00:06:40.5Z",
}


class TestReadPicksFromJson:
    def test_entries_become_pick_records(self, tmp_path: Path) -> None:
        path = tmp_path / "picks.json"
        path.write_text(json.dumps([_PICK_DATA, dict(_PICK_DATA, phase="S")]))
        first, second = read_picks_from_json(str(path))
        assert first.channel == ChannelIdentity.from_codes("IU", "ANMO", "00", "BHZ")
        assert first.event_time == Timestamp("2020-01-01T00:00:00Z")
        assert first.pick.phase_name == "P"
        assert first.pick.time == Timestamp("2020-01-01T00:06:40.5Z")
        assert (first.pick.field, second.pick.field) == ("entry 0", "entry 1")
        assert second.pick.phase_name == "S"

    def test_codes_are_stripped(self, tmp_path: Path) -> None:
        path = tmp_path / "picks.json"
        entry = dict(
            _PICK_DATA,
            network_code=" IU ",
            station_code=" ANMO ",
            location_code=" 00 ",
            channel_code=" BHZ ",
        )
        path.write_text(json.dumps([entry]))
        (record,) = read_picks_from_json(str(path))
        assert record.channel == ChannelIdentity.from_codes("IU", "ANMO", "00", "BHZ")

    @pytest.mark.parametrize(
        "entry",
        [
            {k: v for k, v in _PICK_DATA.items() if k != "phase"},
            dict(_PICK_DATA, extra="x"),
            dict(_PICK_DATA, phase=""),
            dict(_PICK_DATA, channel_code="BH"),
            dict(_PICK_DATA, station_code=" "),
            dict(_PICK_DATA, time="2020-01-01T00:06:40"),
        ],
        ids=[
            "no-phase",
            "extra-field",
            "empty-phase",
            "no-component",
            "blank-station",
            "naive-time",
        ],
    )
    def test_invalid_entry_is_refused(
        self, tmp_path: Path, entry: dict[str, str]
    ) -> None:
        path = tmp_path / "picks.json"
        path.write_text(json.dumps([entry]))
        with pytest.raises(ValidationError):
            read_picks_from_json(str(path))

    def test_object_instead_of_list_is_refused(self, tmp_path: Path) -> None:
        path = tmp_path / "picks.json"
        path.write_text(json.dumps(_PICK_DATA))
        with pytest.raises(ValidationError):
            read_picks_from_json(str(path))
