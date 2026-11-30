"""Functional tests for CLI commands that read and write phase and seismogram parameters.

All commands are invoked in-process via `app()` with `aimbat.db.engine`
monkeypatched to the test fixture's in-memory database. The `dump`
sub-commands are used as the source of truth for verifying parameter changes.
The rules for changing parameters are tested against `aimbat.actions` and
`aimbat.core`. These tests check how values are parsed and shown.
"""

from collections.abc import Callable
from typing import Any

import pytest
from cli_support import error_text
from sqlalchemy import Engine

from aimbat import settings

type _Cli = Callable[[str | list[str]], None]
type _CliJson = Callable[[str], list[Any] | dict[str, Any]]

_PHASE_PARAMETERS = (
    "completed",
    "min_cc",
    "window_pre",
    "window_post",
    "bandpass_apply",
    "bandpass_fmin",
    "bandpass_fmax",
)


def _phase_id(cli_json: _CliJson, event_id: str) -> str:
    phases = cli_json("phase dump")
    assert isinstance(phases, list)
    return next(p["id"] for p in phases if p["event_id"] == event_id)


def _phase_parameters(cli_json: _CliJson, event_id: str) -> dict[str, Any]:
    phase_id = _phase_id(cli_json, event_id)
    dump = cli_json("phase parameter dump")
    assert isinstance(dump, list)
    return next(p for p in dump if p["phase_id"] == phase_id)


def _seismogram_parameters(
    cli_json: _CliJson, event_id: str, seismogram_id: str
) -> dict[str, Any]:
    dump = cli_json(f"seismogram parameter dump --event-id {event_id}")
    assert isinstance(dump, list)
    return next(p for p in dump if p["seismogram_id"] == seismogram_id)


def _first_member_id(cli_json: _CliJson, event_id: str) -> str:
    members = cli_json(f"seismogram parameter dump --event-id {event_id}")
    assert isinstance(members, list) and members
    return str(members[0]["seismogram_id"])


@pytest.mark.cli
class TestPhaseParameters:
    """Tests for `phase parameter get`, `set`, `dump` and `list`."""

    def test_get_bool(
        self,
        phased_engine: Engine,
        cli: _Cli,
        capsys: pytest.CaptureFixture[str],
        event_id: str,
    ) -> None:
        """Verifies that a bool parameter is printed as `True` or `False`."""
        cli(f"phase parameter get --event-id {event_id} completed")
        assert capsys.readouterr().out.strip() == "False"

    def test_get_float(
        self,
        phased_engine: Engine,
        cli: _Cli,
        capsys: pytest.CaptureFixture[str],
        event_id: str,
    ) -> None:
        """Verifies that a float parameter is printed as a number."""
        cli(f"phase parameter get --event-id {event_id} min_cc")
        assert float(capsys.readouterr().out.strip()) >= 0.0

    def test_get_timedelta(
        self,
        phased_engine: Engine,
        cli: _Cli,
        capsys: pytest.CaptureFixture[str],
        event_id: str,
    ) -> None:
        """Verifies that a timedelta parameter is printed in seconds."""
        cli(f"phase parameter get --event-id {event_id} window_pre")
        assert float(capsys.readouterr().out.strip()) <= 0.0

    @pytest.mark.parametrize(
        ("name", "value", "expected"),
        [
            ("completed", "true", True),
            ("bandpass_apply", "false", False),
            ("min_cc", "0.42", 0.42),
            ("window_pre", "-20", -20.0),
            ("window_post", "20s", 20.0),
        ],
        ids=["bool-true", "bool-false", "float", "timedelta-bare", "timedelta-unit"],
    )
    def test_set(
        self,
        phased_engine: Engine,
        cli: _Cli,
        cli_json: _CliJson,
        event_id: str,
        name: str,
        value: str,
        expected: object,
    ) -> None:
        """Verifies that a value given on the command line is parsed and stored."""
        cli(f"phase parameter set --event-id {event_id} {name} {value}")

        assert _phase_parameters(cli_json, event_id)[name] == pytest.approx(expected)

    def test_refusal_shows_the_message_of_pysmo(
        self,
        phased_engine: Engine,
        cli: _Cli,
        cli_json: _CliJson,
        capsys: pytest.CaptureFixture[str],
        event_id: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A bandpass above the Nyquist frequency is refused in pysmo's words."""
        seismograms = cli_json("seismogram dump")
        assert isinstance(seismograms, list)
        nyquist = 0.5 / max(
            s["delta"] for s in seismograms if s["event_id"] == event_id
        )
        cli(f"phase parameter set --event-id {event_id} bandpass_apply false")
        cli(f"phase parameter set --event-id {event_id} bandpass_fmax {nyquist + 1}")
        monkeypatch.setattr(settings, "log_level", "INFO")
        capsys.readouterr()

        with pytest.raises(SystemExit) as exc_info:
            cli(f"phase parameter set --event-id {event_id} bandpass_apply true")

        assert exc_info.value.code == 1
        assert (
            f"bandpass_fmax must be below the Nyquist frequency ({nyquist} Hz)."
            in error_text(capsys.readouterr().err)
        )
        assert _phase_parameters(cli_json, event_id)["bandpass_apply"] is False

    def test_dump(self, phased_engine: Engine, cli_json: _CliJson) -> None:
        """Verifies that the dump has every parameter for every phase."""
        dump = cli_json("phase parameter dump")
        phases = cli_json("phase dump")
        assert isinstance(dump, list)
        assert len(dump) == len(phases) > 1
        for entry in dump:
            assert set(_PHASE_PARAMETERS) <= entry.keys()

    @pytest.mark.parametrize("flags", ["", "--raw"])
    def test_list(
        self,
        phased_engine: Engine,
        cli: _Cli,
        capsys: pytest.CaptureFixture[str],
        event_id: str,
        flags: str,
    ) -> None:
        """Verifies that the list command prints a table for one event."""
        cli(f"phase parameter list {flags} --event-id {event_id}")
        assert capsys.readouterr().out

    def test_list_all_events(
        self,
        phased_engine: Engine,
        cli: _Cli,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Verifies that `--event-id all` prints a table for every event."""
        cli("phase parameter list --event-id all")
        assert capsys.readouterr().out


@pytest.mark.cli
class TestSeismogramParameters:
    """Tests for `seismogram parameter get`, `set`, `dump` and `list`."""

    @pytest.mark.parametrize(
        ("name", "default"), [("select", "True"), ("flip", "False")]
    )
    @pytest.mark.parametrize("short", [False, True], ids=["full-id", "short-id"])
    def test_get(
        self,
        phased_engine: Engine,
        cli: _Cli,
        cli_json: _CliJson,
        capsys: pytest.CaptureFixture[str],
        event_id: str,
        name: str,
        default: str,
        short: bool,
    ) -> None:
        """Verifies that a parameter is read by full or shortened ID."""
        seismogram_id = _first_member_id(cli_json, event_id)
        capsys.readouterr()

        cli(
            f"seismogram parameter get {name} "
            f"--id {seismogram_id[:8] if short else seismogram_id}"
        )

        assert capsys.readouterr().out.strip() == default

    @pytest.mark.parametrize(
        ("name", "value", "expected"),
        [("select", "false", False), ("flip", "true", True)],
    )
    @pytest.mark.parametrize("short", [False, True], ids=["full-id", "short-id"])
    def test_set(
        self,
        phased_engine: Engine,
        cli: _Cli,
        cli_json: _CliJson,
        event_id: str,
        name: str,
        value: str,
        expected: bool,
        short: bool,
    ) -> None:
        """Verifies that a parameter is set by full or shortened ID."""
        seismogram_id = _first_member_id(cli_json, event_id)

        cli(
            f"seismogram parameter set {name} {value} "
            f"--id {seismogram_id[:8] if short else seismogram_id}"
        )

        assert (
            _seismogram_parameters(cli_json, event_id, seismogram_id)[name] is expected
        )

    def test_dump(
        self, phased_engine: Engine, cli_json: _CliJson, event_id: str
    ) -> None:
        """Verifies that the dump has one entry per member of the phase."""
        dump = cli_json(f"seismogram parameter dump --event-id {event_id}")
        seismograms = cli_json("seismogram dump")
        assert isinstance(dump, list) and isinstance(seismograms, list)
        assert len(dump) == sum(s["event_id"] == event_id for s in seismograms) > 0
        for entry in dump:
            assert {"select", "flip", "refined_pick", "seismogram_id"} <= entry.keys()

    @pytest.mark.parametrize("flags", ["", "--raw"])
    def test_list(
        self,
        phased_engine: Engine,
        cli: _Cli,
        capsys: pytest.CaptureFixture[str],
        event_id: str,
        flags: str,
    ) -> None:
        """Verifies that the list command prints a table."""
        cli(f"seismogram parameter list {flags} --event-id {event_id}")
        assert capsys.readouterr().out
