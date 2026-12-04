"""Functional tests for the project, data, event, station and seismogram commands.

All commands are invoked in-process via `app()` with `aimbat.db.engine`
monkeypatched to the test fixture's in-memory database. The rules behind each
command are tested against `aimbat.actions` and `aimbat.core`. These tests
check that arguments reach them and that results are shown.
"""

import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest
from cli_support import error_text
from sqlalchemy import Engine

from aimbat import actions
from aimbat.actions import AddDataResult

type _Cli = Callable[[str | list[str]], None]
type _CliJson = Callable[[str], list[Any] | dict[str, Any]]


def _only(dump: list[Any] | dict[str, Any]) -> dict[str, Any]:
    assert isinstance(dump, list) and len(dump) == 1
    record: dict[str, Any] = dump[0]
    return record


@pytest.mark.cli
class TestProjectLifecycle:
    """Tests for project commands against an in-memory database."""

    def test_create_project_twice_fails(
        self, patched_engine: Engine, cli: _Cli
    ) -> None:
        """Verifies that creating a project when one already exists fails."""
        with pytest.raises(RuntimeError):
            cli("project create")

    def test_project_info(
        self,
        patched_engine: Engine,
        cli: _Cli,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Verifies that project info displays a panel for an in-memory database."""
        cli("project info")
        output = capsys.readouterr().out
        assert "Project Info" in output
        assert "in-memory database" in output

    def test_delete_project_succeeds_for_in_memory(
        self, patched_engine: Engine, cli: _Cli
    ) -> None:
        """Verifies that project delete completes without error in memory."""
        cli("project delete --yes")


@pytest.mark.cli
class TestDataAdd:
    """Tests for `data add`."""

    def test_add_data(
        self,
        patched_engine: Engine,
        multi_event_data: Sequence[Path],
        cli: _Cli,
        cli_json: _CliJson,
    ) -> None:
        """Verifies that data are added, with no phase and no snapshot."""
        cli(["data", "add", *map(str, multi_event_data), "--no-progress"])

        assert len(cli_json("seismogram dump")) == len(multi_event_data)
        assert cli_json("phase dump") == []
        snapshots = cli_json("snapshot dump")
        assert isinstance(snapshots, dict)
        assert snapshots["snapshots"] == []

    def test_dry_run_and_phases_reach_the_action(
        self,
        patched_engine: Engine,
        multi_event_data: Sequence[Path],
        cli: _Cli,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Verifies that `--dry-run` and `--phases` reach `actions.add_data`."""
        calls: list[dict[str, Any]] = []

        def add_data(*args: Any, **kwargs: Any) -> AddDataResult:
            calls.append(kwargs)
            return AddDataResult(sources=[], pick_changes=[], dry_run=True, warnings=[])

        monkeypatch.setattr(actions, "add_data", add_data)
        cli(["data", "add", *map(str, multi_event_data), "--dry-run", "--phases", "pP"])

        (kwargs,) = calls
        assert kwargs["dry_run"] is True
        assert kwargs["phases"] == ["pP"]

    def test_json_picks(
        self,
        patched_engine: Engine,
        sac_file_good: Path,
        cli: _Cli,
        cli_json: _CliJson,
        capsys: pytest.CaptureFixture[str],
        tmp_path: Path,
    ) -> None:
        """Verifies that `--type json_picks` reaches the import and lists picks."""
        cli(["data", "add", str(sac_file_good), "--no-progress"])
        station, sensor, event, seismogram = (
            _only(cli_json(f"{name} dump"))
            for name in ("station", "sensor", "event", "seismogram")
        )
        picks = tmp_path / "picks.json"
        picks.write_text(
            json.dumps(
                [
                    {
                        "network_code": station["network_code"],
                        "station_code": station["station_code"],
                        "location_code": sensor["location_code"],
                        "channel_code": seismogram["channel_code"],
                        "event_time": event["time"],
                        "phase": "S",
                        "time": seismogram["begin_time"],
                    }
                ]
            )
        )
        capsys.readouterr()
        cli(
            [
                "data",
                "add",
                str(picks),
                "--type",
                "json_picks",
                "--no-progress",
                "--dry-run",
            ]
        )
        output = capsys.readouterr().out
        channel = ".".join(
            (
                station["network_code"],
                station["station_code"],
                sensor["location_code"],
                seismogram["channel_code"],
            )
        )
        assert " S " in output
        assert channel in output
        assert "added" not in output

        picks.write_text(picks.read_text().replace('"S"', '"Sfoo"'))
        cli(["data", "add", str(picks), "--type", "json_picks", "--no-progress"])
        assert "IASPEI" in error_text(capsys.readouterr().err)

    def test_use_sensor_and_event(
        self,
        patched_engine: Engine,
        sac_file_good: Path,
        cli: _Cli,
        cli_json: _CliJson,
        tmp_path: Path,
    ) -> None:
        """Verifies that `--use-sensor` and `--use-event` link to existing records."""
        station_json = tmp_path / "station.json"
        station_json.write_text(
            '{"location_code": "00", "station": {"network_code": "NW", '
            '"station_code": "STAT", "latitude": 10.0, "longitude": 20.0, '
            '"elevation": 100.0}}'
        )
        event_json = tmp_path / "event.json"
        event_json.write_text(
            '{"time": "2020-01-01T00:00:00Z", "latitude": 30.0, '
            '"longitude": 40.0, "depth": 50.0}'
        )
        cli(
            [
                "data",
                "add",
                str(station_json),
                "--type",
                "json_station",
                "--no-progress",
            ]
        )
        cli(["data", "add", str(event_json), "--type", "json_event", "--no-progress"])
        stations = cli_json("station dump")
        sensors = cli_json("sensor dump")
        events = cli_json("event dump")
        assert isinstance(stations, list) and isinstance(events, list)
        assert isinstance(sensors, list)
        assert stations[0]["station_code"] == "STAT"
        assert events[0]["latitude"] == 30.0

        cli(
            [
                "data",
                "add",
                str(sac_file_good),
                "--no-progress",
                "--use-sensor",
                sensors[0]["id"],
                "--use-event",
                events[0]["id"],
            ]
        )

        (seismogram,) = cli_json("seismogram dump")
        assert isinstance(seismogram, dict)
        assert seismogram["sensor_id"] == sensors[0]["id"]
        assert seismogram["event_id"] == events[0]["id"]


@pytest.mark.cli
class TestReads:
    """Smoke tests for the list and dump commands."""

    @pytest.mark.parametrize(
        ("kind", "command"),
        [
            ("data", "data list --event-id all"),
            ("event", "event list"),
            ("station", "station list --event-id all"),
            ("sensor", "sensor list --event-id all"),
            ("seismogram", "seismogram list --event-id all"),
        ],
    )
    def test_list(
        self,
        loaded_engine: Engine,
        cli: _Cli,
        cli_json: _CliJson,
        capsys: pytest.CaptureFixture[str],
        kind: str,
        command: str,
    ) -> None:
        """Verifies that the list command shows every record."""
        records = cli_json(f"{kind} dump")
        assert isinstance(records, list) and records
        cli(f"{command} --raw")
        output = capsys.readouterr().out
        assert all(r["id"] in output for r in records)

    def test_list_for_one_event(
        self,
        loaded_engine: Engine,
        cli: _Cli,
        cli_json: _CliJson,
        capsys: pytest.CaptureFixture[str],
        event_id: str,
    ) -> None:
        """Verifies that `--event-id` selects the seismograms of one event."""
        seismograms = cli_json("seismogram dump")
        assert isinstance(seismograms, list)
        cli(f"seismogram list --event-id {event_id} --raw")
        output = capsys.readouterr().out
        shown = {s["event_id"] for s in seismograms if s["id"] in output}
        assert shown == {event_id}

    @pytest.mark.parametrize(
        "kind", ["data", "event", "station", "sensor", "seismogram"]
    )
    def test_dump(self, loaded_engine: Engine, cli_json: _CliJson, kind: str) -> None:
        """Verifies that the dump command returns a non-empty list."""
        data = cli_json(f"{kind} dump")
        assert isinstance(data, list)
        assert data


@pytest.mark.cli
class TestDelete:
    """Tests for the delete commands."""

    @pytest.mark.parametrize("kind", ["event", "station", "seismogram"])
    @pytest.mark.parametrize("short", [False, True], ids=["full-id", "short-id"])
    def test_delete(
        self,
        loaded_engine: Engine,
        cli: _Cli,
        cli_json: _CliJson,
        kind: str,
        short: bool,
    ) -> None:
        """Verifies that a record is deleted by its full or shortened ID."""
        before = cli_json(f"{kind} dump")
        assert isinstance(before, list)
        target = before[0]["id"]

        cli(f"{kind} delete {target[:8] if short else target} --yes")

        after = cli_json(f"{kind} dump")
        assert isinstance(after, list)
        assert target not in {r["id"] for r in after}
        assert len(after) == len(before) - 1
