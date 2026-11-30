"""Unit tests for aimbat._config."""

import io
import re
from pathlib import Path
from typing import Any

import pytest
from pandas import Timedelta
from pydantic import ValidationError
from rich.console import Console

from aimbat._config import (
    Settings,
    cli_settings_list,
    generate_settings_table_markdown,
    print_settings_table,
    settings,
)


def _capture_pretty(monkeypatch: pytest.MonkeyPatch) -> str:
    """Call print_settings_table(pretty=True) and return plain rendered output.

    Args:
        monkeypatch (pytest.MonkeyPatch): Fixture to mock objects/attributes.

    Returns:
        str: The captured output string.
    """
    buffer = io.StringIO()
    console = Console(file=buffer, highlight=False, no_color=True, width=500)
    monkeypatch.setattr("aimbat._cli.common._table.Console", lambda: console)
    print_settings_table(pretty=True)
    return buffer.getvalue()


class TestSettings:
    """Tests for the Settings class configuration."""

    def test_db_url_derived_from_project(self) -> None:
        """Verifies that db_url is derived from the project path by default."""
        s = Settings()
        assert str(s.project) in s.db_url

    def test_db_url_custom_not_overridden(self) -> None:
        """Verifies that a custom db_url is preserved."""
        s = Settings(db_url="sqlite:///custom.db")
        assert s.db_url == "sqlite:///custom.db"

    @pytest.mark.parametrize(
        "name",
        ["weird?name.db", "hash#name.db", "data%set.db", "data%41.db", "a%3Fb.db"],
    )
    def test_db_url_round_trips_special_characters_in_project(self, name: str) -> None:
        """`?`, `#` and `%` in `project` must map back to exactly that file.

        Regression test: unescaped, `?` and `#` truncate the path, and a `%XX`
        sequence is decoded into a different file name.
        """
        from sqlalchemy.engine import make_url

        s = Settings(project=Path(name))
        assert make_url(s.db_url).database == name

    def test_event_duplicate_raise_tolerance_must_exceed_tolerance(self) -> None:
        """Verifies that an equal (or smaller) raise tolerance is rejected."""
        with pytest.raises(ValidationError):
            Settings(
                event_duplicate_tolerance=Timedelta(seconds=1),
                event_duplicate_raise_tolerance=Timedelta(seconds=1),
            )

    def test_bandpass_fmin_rejects_zero(self) -> None:
        """Verifies that bandpass_fmin must be strictly positive."""
        with pytest.raises(ValidationError):
            Settings(bandpass_fmin=0)

    def test_env_file_keys_of_other_tools_are_ignored(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Regression test: an `.env` key that names no setting made `Settings()` fail."""
        (tmp_path / ".env").write_text("OTHER_TOOL_KEY=1\nAIMBAT_BANDPASS_FMAX=3\n")
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("AIMBAT_BANDPASS_FMAX", raising=False)
        assert Settings().bandpass_fmax == 3


class TestPrintSettingsTablePlain:
    """Tests for print_settings_table with pretty=False."""

    def test_contains_setting_names(self, capsys: pytest.CaptureFixture[str]) -> None:
        """Verifies that output contains setting names in uppercase.

        Args:
            capsys (pytest.CaptureFixture[str]): Fixture to capture stdout/stderr.
        """
        import json

        print_settings_table(pretty=False)
        output = capsys.readouterr().out
        for k in json.loads(Settings().model_dump_json()):
            assert k.upper() in output

    def test_contains_env_prefix(self, capsys: pytest.CaptureFixture[str]) -> None:
        """Verifies that output contains the environment variable prefix.

        Args:
            capsys (pytest.CaptureFixture[str]): Fixture to capture stdout/stderr.
        """
        print_settings_table(pretty=False)
        output = capsys.readouterr().out
        assert "AIMBAT_" in output

    def test_contains_values(self, capsys: pytest.CaptureFixture[str]) -> None:
        """Verifies that output contains current setting values.

        Args:
            capsys (pytest.CaptureFixture[str]): Fixture to capture stdout/stderr.
        """
        print_settings_table(pretty=False)
        output = capsys.readouterr().out
        assert str(settings.project) in output
        assert str(settings.logfile) in output

    def test_format_is_key_equals_value(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Verifies that output lines are formatted as KEY=VALUE.

        Args:
            capsys (pytest.CaptureFixture[str]): Fixture to capture stdout/stderr.
        """
        print_settings_table(pretty=False)
        output = capsys.readouterr().out
        for line in output.strip().splitlines():
            assert "=" in line


class TestPrintSettingsTablePretty:
    """Tests for print_settings_table with pretty=True."""

    def test_lists_every_setting_with_its_value(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verifies that the table has a row for every setting, with its value
        and environment variable.

        Args:
            monkeypatch (pytest.MonkeyPatch): Fixture to mock objects/attributes.
        """
        import json

        output = _capture_pretty(monkeypatch)
        for k in json.loads(Settings().model_dump_json()):
            assert k in output
            assert f"AIMBAT_{k.upper()}" in output
        assert str(settings.project) in output
        assert str(settings.logfile) in output


class TestGenerateSettingsTableMarkdown:
    """Tests for generate_settings_table_markdown."""

    def test_contains_table_header(self) -> None:
        """Verifies the output contains the markdown table header."""
        output = generate_settings_table_markdown()
        assert "| Environment Variable |" in output
        assert "| Default |" in output
        assert "| Description |" in output

    def test_contains_all_env_var_names(self) -> None:
        """Verifies that every setting appears as an AIMBAT_ environment variable."""
        import json

        output = generate_settings_table_markdown()
        for name in json.loads(Settings().model_dump_json()):
            assert f"AIMBAT_{name.upper()}" in output

    def test_uses_true_defaults_not_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verifies that env var overrides do not affect the generated table."""
        monkeypatch.setenv("AIMBAT_LOG_LEVEL", "DEBUG")
        output = generate_settings_table_markdown()
        # Default is INFO; DEBUG must not appear as a value
        lines = [li for li in output.splitlines() if "AIMBAT_LOG_LEVEL" in li]
        assert len(lines) == 1
        assert "`INFO`" in lines[0]
        assert "`DEBUG`" not in lines[0]

    def test_pipe_in_description_is_escaped(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verifies that a pipe in a description does not split its cell."""
        field = Settings.model_fields["log_level"]
        monkeypatch.setattr(field, "description", "left | right")

        output = generate_settings_table_markdown()

        for line in output.splitlines():
            assert len(re.split(r"(?<!\\)\|", line)) == 5, line
        (row,) = (li for li in output.splitlines() if "AIMBAT_LOG_LEVEL" in li)
        assert "left \\| right" in row


class TestCliSettingsList:
    """Tests for the cli_settings_list function."""

    def test_delegates_to_print_settings_table(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verifies that the function calls print_settings_table with the correct argument.

        Args:
            monkeypatch (pytest.MonkeyPatch): Fixture to mock objects/attributes.
        """
        calls: list[dict[str, Any]] = []
        monkeypatch.setattr(
            "aimbat._config.print_settings_table",
            lambda pretty: calls.append({"pretty": pretty}),
        )
        cli_settings_list(pretty=True)
        assert calls == [{"pretty": True}]

    def test_default_pretty_is_true(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verifies that 'pretty' defaults to True.

        Args:
            monkeypatch (pytest.MonkeyPatch): Fixture to mock objects/attributes.
        """
        calls: list[dict[str, Any]] = []
        monkeypatch.setattr(
            "aimbat._config.print_settings_table",
            lambda pretty: calls.append({"pretty": pretty}),
        )
        cli_settings_list()
        assert calls[0]["pretty"] is True
