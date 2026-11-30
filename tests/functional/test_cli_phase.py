"""Functional tests for `phase add`, `phase delete` and selecting a phase.

The rules of phases are tested against `aimbat.actions` and `aimbat.core`.
These tests check that arguments reach them and that results are shown.
"""

from collections.abc import Callable
from typing import Any

import pytest
from cli_support import error_text
from sqlalchemy import Engine

from aimbat import settings

type _Cli = Callable[[str | list[str]], None]
type _CliJson = Callable[[str], list[Any] | dict[str, Any]]


def _phases(cli_json: _CliJson, event_id: str) -> list[tuple[str, str]]:
    phases = cli_json("phase dump")
    assert isinstance(phases, list)
    return sorted(
        (p["name"], p["component"]) for p in phases if p["event_id"] == event_id
    )


@pytest.mark.cli
class TestPhaseAdd:
    def test_adds_with_its_members(
        self,
        loaded_engine: Engine,
        cli: _Cli,
        cli_json: _CliJson,
        capsys: pytest.CaptureFixture[str],
        event_id: str,
    ) -> None:
        """A lower-case component is upper-cased, and the members are counted."""
        capsys.readouterr()
        cli(f"phase add P z --event-id {event_id}")
        assert "Added phase P (Z) with" in capsys.readouterr().out
        assert _phases(cli_json, event_id) == [("P", "Z")]

    @pytest.mark.parametrize(("name", "warned"), [("Pfoo", True), ("P", False)])
    def test_warns_on_a_non_standard_name(
        self,
        loaded_engine: Engine,
        cli: _Cli,
        cli_json: _CliJson,
        capsys: pytest.CaptureFixture[str],
        event_id: str,
        name: str,
        warned: bool,
    ) -> None:
        capsys.readouterr()
        cli(f"phase add {name} Z --event-id {event_id}")
        assert ("IASPEI" in error_text(capsys.readouterr().err)) is warned
        assert _phases(cli_json, event_id) == [(name, "Z")]

    def test_refused_without_members(
        self,
        loaded_engine: Engine,
        cli: _Cli,
        cli_json: _CliJson,
        capsys: pytest.CaptureFixture[str],
        event_id: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(settings, "log_level", "INFO")
        with pytest.raises(SystemExit) as exc_info:
            cli(f"phase add P T --event-id {event_id}")
        assert exc_info.value.code == 1
        assert "Its components: Z" in error_text(capsys.readouterr().err)
        assert _phases(cli_json, event_id) == []


@pytest.mark.cli
class TestPhaseSelection:
    @pytest.fixture
    def two_phases(self, loaded_engine: Engine, cli: _Cli, event_id: str) -> str:
        cli(f"phase add P Z --event-id {event_id}")
        cli(f"phase add pP Z --event-id {event_id}")
        return event_id

    def test_delete_by_name(
        self, cli: _Cli, cli_json: _CliJson, two_phases: str
    ) -> None:
        cli(f"phase delete --event-id {two_phases} --phase pP --yes")
        assert _phases(cli_json, two_phases) == [("P", "Z")]

    def test_name_from_the_environment(
        self,
        cli: _Cli,
        cli_json: _CliJson,
        two_phases: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("DEFAULT_PHASE", "pP")
        cli(f"phase delete --event-id {two_phases} --yes")
        assert _phases(cli_json, two_phases) == [("P", "Z")]

    @pytest.mark.parametrize("value", ["z", " Z "])
    def test_component_from_the_environment(
        self,
        cli: _Cli,
        cli_json: _CliJson,
        loaded_engine: Engine,
        event_id: str,
        monkeypatch: pytest.MonkeyPatch,
        value: str,
    ) -> None:
        cli(f"phase add P Z --event-id {event_id}")
        monkeypatch.setenv("DEFAULT_COMPONENT", value)
        cli(f"phase delete --event-id {event_id} --yes")
        assert _phases(cli_json, event_id) == []

    @pytest.mark.parametrize(
        ("option", "applies"), [("", True), ("--phase pP", True), ("--phase P", False)]
    )
    def test_component_follows_the_default_phase(
        self,
        cli: _Cli,
        cli_json: _CliJson,
        two_phases: str,
        monkeypatch: pytest.MonkeyPatch,
        option: str,
        applies: bool,
    ) -> None:
        """`DEFAULT_COMPONENT` applies to the name in `DEFAULT_PHASE` only.

        The phases are on Z, so where the default T applies no phase is found.
        """
        monkeypatch.setattr(settings, "log_level", "INFO")
        monkeypatch.setenv("DEFAULT_PHASE", "pP")
        monkeypatch.setenv("DEFAULT_COMPONENT", "T")
        command = f"phase delete --event-id {two_phases} {option} --yes"
        if applies:
            with pytest.raises(SystemExit):
                cli(command)
            assert len(_phases(cli_json, two_phases)) == 2
        else:
            cli(command)
            assert _phases(cli_json, two_phases) == [("pP", "Z")]

    @pytest.mark.parametrize("variable", ["DEFAULT_PHASE", "DEFAULT_COMPONENT"])
    def test_blank_environment_is_unset(
        self,
        cli: _Cli,
        cli_json: _CliJson,
        loaded_engine: Engine,
        event_id: str,
        monkeypatch: pytest.MonkeyPatch,
        variable: str,
    ) -> None:
        cli(f"phase add P Z --event-id {event_id}")
        monkeypatch.setenv(variable, "")
        cli(f"phase delete --event-id {event_id} --yes")
        assert _phases(cli_json, event_id) == []

    def test_several_phases_need_a_name(
        self,
        cli: _Cli,
        cli_json: _CliJson,
        capsys: pytest.CaptureFixture[str],
        two_phases: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(settings, "log_level", "INFO")
        with pytest.raises(SystemExit) as exc_info:
            cli(f"phase delete --event-id {two_phases} --component Z --yes")
        assert exc_info.value.code == 1
        assert "Error" in capsys.readouterr().err
        assert len(_phases(cli_json, two_phases)) == 2
