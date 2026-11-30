"""Functional tests for the AIMBAT project commands on a database file."""

from collections.abc import Callable
from pathlib import Path

import pytest
from sqlalchemy import Engine


class TestProjectLifecycleWithFile:
    """Tests for project creation, information and deletion on a database file."""

    def test_create_project(
        self, engine_from_file: Engine, cli: Callable[[str], None], db_path: Path
    ) -> None:
        cli("project create")

        assert db_path.exists()

    def test_project_info(
        self,
        engine_from_file: Engine,
        cli: Callable[[str], None],
        db_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Project info shows the database file and `—` where no event is resolved."""
        cli("project create")
        capsys.readouterr()

        cli("project info")

        out = capsys.readouterr().out
        assert "Project Info" in out
        assert db_path.name in out
        assert "None" not in out

    def test_delete_project(
        self, engine_from_file: Engine, cli: Callable[[str], None], db_path: Path
    ) -> None:
        cli("project create")

        cli("project delete --yes")

        assert not db_path.exists()

    def test_delete_project_without_yes_does_not_delete(
        self,
        engine_from_file: Engine,
        cli: Callable[[str], None],
        db_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Without an interactive terminal, `project delete` declines safely."""

        def _no_terminal(*args: object, **kwargs: object) -> bool:
            raise EOFError

        monkeypatch.setattr("rich.prompt.Confirm.ask", _no_terminal)
        cli("project create")

        cli("project delete")

        assert db_path.exists()
