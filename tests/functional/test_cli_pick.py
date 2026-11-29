"""Functional tests for `pick list`, `pick dump` and `pick delete`.

The rules of picks are tested against `aimbat.actions` and `aimbat.core`.
These tests check that arguments reach them and that results are shown.
"""

import uuid
from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy import Engine
from sqlalchemy.exc import NoResultFound

type _Cli = Callable[[str | list[str]], None]
type _CliJson = Callable[[str], list[Any] | dict[str, Any]]


def _pick_ids(cli_json: _CliJson) -> list[str]:
    picks = cli_json("pick dump")
    assert isinstance(picks, list)
    return [p["id"] for p in picks]


@pytest.mark.cli
class TestPick:
    def test_list_for_an_event(
        self,
        loaded_engine: Engine,
        cli: _Cli,
        capsys: pytest.CaptureFixture[str],
        event_id: str,
    ) -> None:
        capsys.readouterr()
        cli(f"pick list --event-id {event_id}")
        assert "picks for event" in capsys.readouterr().out

    @pytest.mark.parametrize("target", ["event", "all"])
    def test_list_summary(
        self,
        loaded_engine: Engine,
        cli: _Cli,
        capsys: pytest.CaptureFixture[str],
        event_id: str,
        target: str,
    ) -> None:
        capsys.readouterr()
        cli(f"pick list {event_id if target == 'event' else 'all'} --summary")
        out = capsys.readouterr().out
        assert "pick summary for" in out
        assert "Seismograms" in out
        assert ("Event ID" in out) is (target == "all")

    def test_list_all_raw(
        self,
        loaded_engine: Engine,
        cli: _Cli,
        cli_json: _CliJson,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        first = _pick_ids(cli_json)[0]
        capsys.readouterr()
        cli("pick list all --raw")
        assert first in capsys.readouterr().out

    def test_dump(self, loaded_engine: Engine, cli_json: _CliJson) -> None:
        picks = cli_json("pick dump")
        assert isinstance(picks, list) and picks
        assert {"id", "seismogram_id", "phase_name", "time"} <= set(picks[0])
        aliased = cli_json("pick dump --alias")
        assert isinstance(aliased, list)
        assert {"seismogramId", "phaseName"} <= set(aliased[0])
        assert [p["id"] for p in aliased] == [p["id"] for p in picks]

    @pytest.mark.parametrize("short", [False, True], ids=["full-id", "short-id"])
    def test_delete(
        self, loaded_engine: Engine, cli: _Cli, cli_json: _CliJson, short: bool
    ) -> None:
        first, *rest = _pick_ids(cli_json)
        cli(f"pick delete {first[:8] if short else first} --yes")
        assert _pick_ids(cli_json) == rest

    def test_delete_unknown_id(
        self, loaded_engine: Engine, cli: _Cli, cli_json: _CliJson
    ) -> None:
        before = _pick_ids(cli_json)
        with pytest.raises((SystemExit, NoResultFound)):
            cli(f"pick delete {uuid.uuid4()} --yes")
        assert _pick_ids(cli_json) == before

    def test_declined_confirmation_deletes_nothing(
        self,
        loaded_engine: Engine,
        cli: _Cli,
        cli_json: _CliJson,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr("rich.prompt.Confirm.ask", lambda *a, **k: False)
        before = _pick_ids(cli_json)
        cli(f"pick delete {before[0]}")
        assert _pick_ids(cli_json) == before
