"""Functional tests for the AIMBAT snapshot CLI commands.

All commands are invoked in-process via `app()` with `aimbat.db.engine`
monkeypatched to the test fixture's in-memory database. The `snapshot dump`
JSON output is used as the ground truth for ID verification after mutations.
The rules for snapshots are tested against `aimbat.actions` and
`aimbat.core`. These tests check that arguments reach them and that results
are shown.
"""

import json
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import Engine
from sqlmodel import Session, select

from aimbat import actions, settings
from aimbat.models import AimbatPhase

type _Cli = Callable[[str | list[str]], None]
type _CliJson = Callable[[str], list[Any] | dict[str, Any]]


def _dump(cli_json: _CliJson) -> dict[str, Any]:
    data = cli_json("snapshot dump")
    assert isinstance(data, dict)
    return data


def _created(cli_json: _CliJson) -> list[dict[str, Any]]:
    """The snapshots that are not the automatic one of `phase add`."""
    return [s for s in _dump(cli_json)["snapshots"] if not s["automatic"]]


@pytest.fixture
def snapshot_id(
    phased_engine: Engine, cli: _Cli, cli_json: _CliJson, event_id: str
) -> str:
    """Creates a snapshot of the phase of the first event through the CLI.

    Returns:
        The ID of the snapshot.
    """
    cli(f"snapshot create --event-id {event_id} --comment fixture")
    (snapshot,) = _created(cli_json)
    return str(snapshot["id"])


@pytest.mark.cli
class TestSnapshotCreate:
    """Tests for `snapshot create`."""

    @pytest.mark.parametrize(
        ("flags", "comment"), [("", None), ("--comment my-comment", "my-comment")]
    )
    def test_create(
        self,
        phased_engine: Engine,
        cli: _Cli,
        cli_json: _CliJson,
        event_id: str,
        flags: str,
        comment: str | None,
    ) -> None:
        """Verifies that a snapshot is created with the comment given, if any."""
        cli(f"snapshot create --event-id {event_id} {flags}")

        (snapshot,) = _created(cli_json)
        assert snapshot["comment"] == comment
        frozen = [
            p
            for p in _dump(cli_json)["phase_parameters"]
            if p["snapshot_id"] == snapshot["id"]
        ]
        assert len(frozen) == 1


@pytest.mark.cli
class TestSnapshotDelete:
    """Tests for `snapshot delete`."""

    @pytest.mark.parametrize("short", [False, True], ids=["full-id", "short-id"])
    def test_delete(
        self, cli: _Cli, cli_json: _CliJson, snapshot_id: str, short: bool
    ) -> None:
        """Verifies that a snapshot is deleted by its full or shortened ID."""
        cli(f"snapshot delete {snapshot_id[:8] if short else snapshot_id} --yes")

        assert _created(cli_json) == []

    def test_unknown_id_is_reported(
        self,
        loaded_engine: Engine,
        cli: _Cli,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Verifies that an unknown ID exits with an error panel."""
        # At INFO, handle_issues prints the panel and exits instead of raising.
        monkeypatch.setattr(settings, "log_level", "INFO")
        with pytest.raises(SystemExit) as exc_info:
            cli("snapshot delete 00000000-0000-0000-0000-000000000000 --yes")
        assert exc_info.value.code == 1
        output = capsys.readouterr().err
        assert "Error" in output
        assert "No snapshot found" in output


@pytest.mark.cli
class TestSnapshotRollback:
    """Tests for `snapshot rollback`."""

    @pytest.mark.parametrize("short", [False, True], ids=["full-id", "short-id"])
    def test_rollback(
        self,
        cli: _Cli,
        cli_json: _CliJson,
        capsys: pytest.CaptureFixture[str],
        event_id: str,
        snapshot_id: str,
        short: bool,
    ) -> None:
        """Verifies that a rollback by full or shortened ID restores parameters."""
        cli(f"phase parameter set completed true --event-id {event_id}")

        cli(f"snapshot rollback {snapshot_id[:8] if short else snapshot_id} --yes")

        capsys.readouterr()
        cli(f"phase parameter get completed --event-id {event_id}")
        assert capsys.readouterr().out.strip() == "False"


@pytest.mark.cli
class TestSnapshotReads:
    """Tests for `snapshot dump`, `list` and `details`."""

    def test_dump_empty(self, loaded_engine: Engine, cli_json: _CliJson) -> None:
        """Verifies that every list in the dump is empty without snapshots."""
        data = _dump(cli_json)
        assert {"snapshots", "phase_parameters", "seismogram_parameters"} <= data.keys()
        assert all(entries == [] for entries in data.values())

    def test_dump_ids_are_consistent(
        self, cli_json: _CliJson, snapshot_id: str
    ) -> None:
        """Verifies that frozen entries refer to the snapshots listed."""
        data = _dump(cli_json)
        ids = {s["id"] for s in data["snapshots"]}
        assert snapshot_id in ids
        for name in ("phase_parameters", "seismogram_parameters"):
            assert {entry["snapshot_id"] for entry in data[name]} == ids
        # Only valid quality is frozen, so a snapshot may have none.
        for name in ("phase_quality", "seismogram_quality"):
            assert {entry["snapshot_id"] for entry in data[name]} <= ids

    def test_dump_includes_frozen_quality(
        self, phased_engine: Engine, cli: _Cli, cli_json: _CliJson, event_id: str
    ) -> None:
        """Verifies that valid CC values frozen in a snapshot are dumped."""
        with Session(phased_engine) as session:
            phase_id = session.exec(
                select(AimbatPhase.id).where(
                    AimbatPhase.event_id == uuid.UUID(event_id)
                )
            ).one()
        actions.prepare_iccs(phase_id)
        cli(f"snapshot create --event-id {event_id}")

        (snapshot,) = _created(cli_json)
        frozen = _dump(cli_json)["seismogram_quality"]
        assert snapshot["id"] in {entry["snapshot_id"] for entry in frozen}

    @pytest.mark.parametrize(
        ("flags", "expected"),
        [
            ("--event-id {event_id}", "Snapshots of phase P (Z)"),
            ("--raw --event-id {event_id}", "ID"),
        ],
        ids=["formatted", "raw"],
    )
    def test_list(
        self,
        cli: _Cli,
        capsys: pytest.CaptureFixture[str],
        event_id: str,
        snapshot_id: str,
        flags: str,
        expected: str,
    ) -> None:
        """Verifies that the list command shows the snapshot."""
        capsys.readouterr()
        cli(f"snapshot list {flags.format(event_id=event_id)}")
        output = capsys.readouterr().out
        assert expected in output
        assert "fixture" in output

    @pytest.mark.parametrize(
        ("short", "flags"),
        [(False, ""), (True, ""), (False, "--raw")],
        ids=["full-id", "short-id", "raw"],
    )
    def test_details(
        self,
        cli: _Cli,
        capsys: pytest.CaptureFixture[str],
        snapshot_id: str,
        short: bool,
        flags: str,
    ) -> None:
        """Verifies that the details command shows the saved parameters."""
        capsys.readouterr()
        cli(f"snapshot details {snapshot_id[:8] if short else snapshot_id} {flags}")
        assert "Saved phase parameters" in capsys.readouterr().out


@pytest.mark.cli
class TestSnapshotPreview:
    """Tests for `snapshot preview`."""

    @patch("aimbat.plot.plot_stack")
    def test_stack(self, mock_plot: MagicMock, cli: _Cli, snapshot_id: str) -> None:
        """Verifies that the stack is plotted without `--matrix`."""
        cli(f"snapshot preview {snapshot_id}")
        mock_plot.assert_called_once()

    @patch("aimbat.plot.plot_matrix_image")
    def test_matrix(self, mock_plot: MagicMock, cli: _Cli, snapshot_id: str) -> None:
        """Verifies that the matrix image is plotted with `--matrix`."""
        cli(f"snapshot preview {snapshot_id} --matrix")
        mock_plot.assert_called_once()


@pytest.mark.cli
class TestSnapshotResults:
    """Tests for `snapshot results`."""

    def test_stdout(
        self, cli: _Cli, capsys: pytest.CaptureFixture[str], snapshot_id: str
    ) -> None:
        """Verifies that the results are printed as JSON with the expected fields."""
        capsys.readouterr()
        cli(f"snapshot results {snapshot_id}")
        result = json.loads(capsys.readouterr().out)
        assert {
            "snapshot_id",
            "event_id",
            "event_time",
            "phase_name",
            "phase_component",
            "mccc_rmse",
            "seismograms",
        } <= result.keys()
        assert result["seismograms"]
        assert {
            "seismogram_id",
            "network_code",
            "station_code",
            "location_code",
            "channel_code",
            "flip",
            "refined_pick",
        } <= result["seismograms"][0].keys()

    def test_by_alias(
        self, cli: _Cli, capsys: pytest.CaptureFixture[str], snapshot_id: str
    ) -> None:
        """Verifies that `--alias` produces camelCase keys."""
        capsys.readouterr()
        cli(f"snapshot results {snapshot_id} --alias")
        result = json.loads(capsys.readouterr().out)
        assert "snapshotId" in result
        assert "snapshot_id" not in result
        assert "seismogramId" in result["seismograms"][0]
        assert "seismogram_id" not in result["seismograms"][0]

    def test_output_to_file(self, cli: _Cli, snapshot_id: str, tmp_path: Path) -> None:
        """Verifies that `--output` writes a JSON file."""
        out_file = tmp_path / "results.json"

        cli(["snapshot", "results", snapshot_id, "--output", str(out_file)])

        assert json.loads(out_file.read_text())["seismograms"]

    def test_output_rejects_directory(
        self, cli: _Cli, snapshot_id: str, tmp_path: Path
    ) -> None:
        """Verifies that a directory given as `--output` is rejected."""
        with pytest.raises(SystemExit):
            cli(["snapshot", "results", snapshot_id, "--output", str(tmp_path)])

    def test_output_refuses_to_overwrite_without_force(
        self, cli: _Cli, snapshot_id: str, tmp_path: Path
    ) -> None:
        """Verifies that `--output` overwrites an existing file only with `--force`."""
        out_file = tmp_path / "results.json"
        out_file.write_text("pre-existing content")

        with pytest.raises(FileExistsError):
            cli(["snapshot", "results", snapshot_id, "--output", str(out_file)])
        assert out_file.read_text() == "pre-existing content"

        cli(["snapshot", "results", snapshot_id, "--output", str(out_file), "--force"])
        assert out_file.read_text() != "pre-existing content"
