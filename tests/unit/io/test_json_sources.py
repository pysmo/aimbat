"""Unit tests for aimbat.io.json."""

import json
from pathlib import Path

import pytest
from pandas import Timestamp
from pydantic import ValidationError

from aimbat.io.json import (
    create_event_from_json,
    create_station_from_json,
    read_picks_from_json,
)
from aimbat.models import AimbatEvent, AimbatStation

_STATION_DATA: dict[str, str | float] = {
    "name": "ANMO",
    "network": "IU",
    "location": "00",
    "channel": "BHZ",
    "latitude": 34.9459,
    "longitude": -106.4572,
    "elevation": 1820.0,
}

_EVENT_DATA: dict[str, str | float] = {
    "time": "2020-01-01T00:00:00Z",
    "latitude": 35.0,
    "longitude": -120.0,
    "depth": 10.0,
}


@pytest.fixture()
def station_json(tmp_path: Path) -> Path:
    """Path to a temporary JSON file containing a station record.

    Args:
        tmp_path: The pytest tmp_path fixture.

    Returns:
        Path to the JSON station file.
    """
    path = tmp_path / "station.json"
    path.write_text(json.dumps(_STATION_DATA))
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
# create_station_from_json
# ===================================================================


class TestCreateStationFromJson:
    """Tests for create_station_from_json."""

    def test_returns_aimbat_station(self, station_json: Path) -> None:
        """Verifies that the function returns an AimbatStation instance.

        Args:
            station_json: Path to a valid JSON station file.
        """
        station = create_station_from_json(station_json)
        assert isinstance(station, AimbatStation)

    def test_fields_match_json(self, station_json: Path) -> None:
        """Verifies that station fields match the JSON values.

        Args:
            station_json: Path to a valid JSON station file.
        """
        station = create_station_from_json(station_json)
        assert station.name == _STATION_DATA["name"]
        assert station.network == _STATION_DATA["network"]
        assert station.location == _STATION_DATA["location"]
        assert station.channel == _STATION_DATA["channel"]
        assert station.latitude == _STATION_DATA["latitude"]
        assert station.longitude == _STATION_DATA["longitude"]
        assert station.elevation == _STATION_DATA["elevation"]

    def test_missing_required_field_raises(self, tmp_path: Path) -> None:
        """Verifies that a JSON file missing required fields raises ValidationError.

        Args:
            tmp_path: Temporary directory path.
        """
        path = tmp_path / "bad_station.json"
        path.write_text(json.dumps({"name": "ANMO"}))
        with pytest.raises(ValidationError):
            create_station_from_json(path)

    def test_nonexistent_file_raises(self, tmp_path: Path) -> None:
        """Verifies that reading from a non-existent file raises FileNotFoundError.

        Args:
            tmp_path: Temporary directory path.
        """
        with pytest.raises(FileNotFoundError):
            create_station_from_json(tmp_path / "missing.json")

    def test_malformed_json_names_the_file(self, tmp_path: Path) -> None:
        """A parse error is wrapped with the offending path, not raised raw."""
        path = tmp_path / "broken.json"
        path.write_text("{not json")
        with pytest.raises(ValueError, match="broken.json is not valid JSON"):
            create_station_from_json(path)

    def test_utf8_content_is_read(self, tmp_path: Path) -> None:
        """Non-ASCII station names round-trip regardless of platform encoding."""
        path = tmp_path / "utf8_station.json"
        data = {**_STATION_DATA, "name": "ÑOÑÓ"}
        path.write_text(json.dumps(data), encoding="utf-8")
        assert create_station_from_json(path).name == "ÑOÑÓ"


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
    "network": "IU",
    "station": "ANMO",
    "location": "00",
    "channel": "BHZ",
    "event_time": "2020-01-01T00:00:00Z",
    "phase": "P",
    "time": "2020-01-01T00:06:40.5Z",
}


class TestReadPicksFromJson:
    def test_entries_become_pick_records(self, tmp_path: Path) -> None:
        path = tmp_path / "picks.json"
        path.write_text(json.dumps([_PICK_DATA, dict(_PICK_DATA, phase="S")]))
        first, second = read_picks_from_json(str(path))
        assert (first.network, first.station, first.location, first.channel) == (
            "IU",
            "ANMO",
            "00",
            "BHZ",
        )
        assert first.event_time == Timestamp("2020-01-01T00:00:00Z")
        assert first.pick.phase_name == "P"
        assert first.pick.time == Timestamp("2020-01-01T00:06:40.5Z")
        assert (first.pick.field, second.pick.field) == ("entry 0", "entry 1")
        assert second.pick.phase_name == "S"

    @pytest.mark.parametrize(
        "entry",
        [
            {k: v for k, v in _PICK_DATA.items() if k != "phase"},
            dict(_PICK_DATA, extra="x"),
            dict(_PICK_DATA, phase=""),
            dict(_PICK_DATA, channel="BH"),
            dict(_PICK_DATA, time="2020-01-01T00:06:40"),
        ],
        ids=["no-phase", "extra-field", "empty-phase", "no-component", "naive-time"],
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
