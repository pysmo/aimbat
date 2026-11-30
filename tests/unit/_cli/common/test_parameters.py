"""Unit tests for aimbat._cli.common."""

from unittest.mock import MagicMock

import pytest
from cyclopts import Token
from sqlalchemy import Engine

from aimbat import settings
from aimbat._cli.common import (
    IccsPlotParameters,
    TableParameters,
    UuidConverter,
    handle_issues,
)
from aimbat.models import AimbatEvent


class TestIccsPlotParameters:
    """Tests for the IccsPlotParameters dataclass."""

    def test_default_context_is_true(self) -> None:
        """Verifies that context defaults to True."""
        params = IccsPlotParameters()
        assert params.context is True

    def test_default_all_seismograms_is_false(self) -> None:
        """Verifies that all_seismograms defaults to False."""
        params = IccsPlotParameters()
        assert params.all_seismograms is False

    def test_context_can_be_set_false(self) -> None:
        """Verifies that context can be set to False."""
        params = IccsPlotParameters(context=False)
        assert params.context is False

    def test_all_seismograms_can_be_set_true(self) -> None:
        """Verifies that all_seismograms can be set to True."""
        params = IccsPlotParameters(all_seismograms=True)
        assert params.all_seismograms is True


class TestTableParameters:
    """Tests for the TableParameters dataclass."""

    def test_default_raw_is_false(self) -> None:
        """Verifies that raw defaults to False."""
        params = TableParameters()
        assert params.raw is False

    def test_raw_can_be_set_true(self) -> None:
        """Verifies that raw can be set to True."""
        params = TableParameters(raw=True)
        assert params.raw is True


class TestHandleIssues:
    """Tests for the handle_issues decorator."""

    def test_returns_value_when_no_exception(self) -> None:
        """Verifies that the decorated function returns its value normally."""

        @handle_issues
        def good() -> int:
            return 42

        assert good() == 42

    def test_passes_args_and_kwargs(self) -> None:
        """Verifies that args and kwargs are forwarded to the wrapped function."""

        @handle_issues
        def add(a: int, b: int = 0) -> int:
            return a + b

        assert add(3, b=4) == 7

    def test_exits_on_exception_in_normal_mode(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verifies that an exception causes SystemExit when not in debug mode."""
        monkeypatch.setattr(settings, "log_level", "INFO")

        @handle_issues
        def boom() -> None:
            raise ValueError("something went wrong")

        with pytest.raises(SystemExit) as exc_info:
            boom()
        assert exc_info.value.code == 1

    def test_reraises_in_debug_mode(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verifies that exceptions propagate normally when in DEBUG mode."""
        monkeypatch.setattr(settings, "log_level", "DEBUG")

        @handle_issues
        def boom() -> None:
            raise ValueError("debug error")

        with pytest.raises(ValueError, match="debug error"):
            boom()

    def test_reraises_in_trace_mode(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verifies that exceptions propagate normally when in TRACE mode."""
        monkeypatch.setattr(settings, "log_level", "TRACE")

        @handle_issues
        def boom() -> None:
            raise RuntimeError("trace error")

        with pytest.raises(RuntimeError, match="trace error"):
            boom()

    def test_preserves_function_name(self) -> None:
        """Verifies that the decorator preserves the original function name."""

        @handle_issues
        def my_function() -> None:
            pass

        assert my_function.__name__ == "my_function"

    def test_preserves_function_docstring(self) -> None:
        """Verifies that the decorator preserves the original function docstring."""

        @handle_issues
        def documented() -> None:
            """My docstring."""

        assert documented.__doc__ == "My docstring."

    def test_exit_prints_error_panel(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verifies that the exception message is printed before exiting."""
        monkeypatch.setattr(settings, "log_level", "INFO")

        @handle_issues
        def boom() -> None:
            raise RuntimeError("panel message")

        with pytest.raises(SystemExit):
            boom()

        # Rich prints to stderr or stdout; capture via sys.stdout fallback
        captured = capsys.readouterr()
        assert "panel message" in captured.out or "panel message" in captured.err


class TestUuidConverterErrorHandling:
    """Tests for `UuidConverter`'s failure-reporting behaviour.

    Cyclopts converters run during argument parsing, before any
    `handle_issues`-wrapped command body executes, so a failure resolving a
    UUID prefix needs to explicitly opt into the same styled-panel /
    debug-mode-passthrough treatment as any other command failure (see
    `run_reporting_issues`) rather than relying on the decorator.
    """

    def test_non_value_error_exits_with_styled_panel(
        self,
        patched_engine: Engine,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """A non-`ValueError` failure while resolving a UUID prefix (e.g. a
        broken DB connection) must exit 1 with a styled panel and the debug
        hint, not propagate as a raw, unstyled traceback. Previously only
        `ValueError`/`TypeError`/`AssertionError` raised by a converter were
        caught, by cyclopts itself - any other exception type crashed raw,
        regardless of `--debug`.
        """
        monkeypatch.setattr(settings, "log_level", "INFO")

        def _boom(*args: object, **kwargs: object) -> None:
            raise RuntimeError("db lookup exploded")

        monkeypatch.setattr("aimbat.utils.string_to_uuid", _boom)

        converter = UuidConverter(AimbatEvent)
        with pytest.raises(SystemExit) as exc_info:
            converter(object, (Token(value="not-a-uuid"),))

        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "db lookup exploded" in captured.err
        assert "run with --debug" in captured.err

    def test_non_value_error_reraises_in_debug_mode(
        self,
        patched_engine: Engine,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The same failure propagates as a real traceback in debug mode,
        matching `handle_issues`'s own debug-mode passthrough.
        """
        monkeypatch.setattr(settings, "log_level", "DEBUG")

        def _boom(*args: object, **kwargs: object) -> None:
            raise RuntimeError("db lookup exploded")

        monkeypatch.setattr("aimbat.utils.string_to_uuid", _boom)

        converter = UuidConverter(AimbatEvent)
        with pytest.raises(RuntimeError, match="db lookup exploded"):
            converter(object, (Token(value="not-a-uuid"),))

    def test_non_value_error_reraises_with_debug_flag_on_argv(
        self,
        patched_engine: Engine,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The same failure also propagates as a traceback when `--debug` is
        on the command line, even though `settings.log_level` alone can't
        reflect it yet: the `_DebugTrait` dataclass that would set it isn't
        constructed until every field, including this converter's, has
        already converted successfully - see `run_reporting_issues`.
        """
        monkeypatch.setattr(settings, "log_level", "INFO")
        monkeypatch.setattr("sys.argv", ["aimbat", "--debug"])

        def _boom(*args: object, **kwargs: object) -> None:
            raise RuntimeError("db lookup exploded")

        monkeypatch.setattr("aimbat.utils.string_to_uuid", _boom)

        converter = UuidConverter(AimbatEvent)
        with pytest.raises(RuntimeError, match="db lookup exploded"):
            converter(object, (Token(value="not-a-uuid"),))


class TestOpenInEditor:
    """Tests for `open_in_editor`'s non-blocking-editor detection."""

    def test_warns_when_editor_returns_fast_with_unchanged_content(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """A sub-second return with unchanged content is the signature of a
        non-blocking GUI launcher that forked a separate window and exited
        immediately - any edit made there would be lost once that window
        closes, since the temp file is already gone by then. Warn instead of
        losing it silently.

        The warning must reach the console, not just `aimbat.log`:
        `configure_logging()` removes loguru's stderr sink, so a
        `logger.warning` call alone is invisible to the user at the moment
        it matters.
        """
        import subprocess

        from aimbat._cli.common._parameters import open_in_editor

        monkeypatch.setenv("EDITOR", "fake-editor")
        monkeypatch.setattr(
            "subprocess.run",
            lambda args, check: subprocess.CompletedProcess(args, 0),
        )
        elapsed = iter([0.0, 0.5])
        monkeypatch.setattr("time.monotonic", lambda: next(elapsed))
        warning = MagicMock()
        monkeypatch.setattr("aimbat.logger.logger.warning", warning)

        result = open_in_editor("original content")

        assert result == "original content"
        warning.assert_called_once()
        assert "fake-editor" in warning.call_args.args[0]
        assert "fake-editor" in capsys.readouterr().err

    def test_warns_on_console_when_editor_exits_nonzero(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """A non-zero editor exit discards the edit; the warning explaining
        that must reach the console, not just `aimbat.log` (see above).
        """
        import subprocess

        from aimbat._cli.common._parameters import open_in_editor

        monkeypatch.setenv("EDITOR", "fake-editor")
        monkeypatch.setattr(
            "subprocess.run",
            lambda args, check: subprocess.CompletedProcess(args, 1),
        )
        warning = MagicMock()
        monkeypatch.setattr("aimbat.logger.logger.warning", warning)

        result = open_in_editor("original content")

        assert result == "original content"
        warning.assert_called_once()
        assert "fake-editor" in capsys.readouterr().err

    def test_no_warning_when_editor_returns_slowly(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A slow return with unchanged content is an ordinary blocking edit
        session where the user made no changes, not a non-blocking-editor
        footgun, so no warning.
        """
        import subprocess

        from aimbat._cli.common._parameters import open_in_editor

        monkeypatch.setenv("EDITOR", "fake-editor")
        monkeypatch.setattr(
            "subprocess.run",
            lambda args, check: subprocess.CompletedProcess(args, 0),
        )
        elapsed = iter([0.0, 2.0])
        monkeypatch.setattr("time.monotonic", lambda: next(elapsed))
        warning = MagicMock()
        monkeypatch.setattr("aimbat.logger.logger.warning", warning)

        result = open_in_editor("original content")

        assert result == "original content"
        warning.assert_not_called()

    def test_no_warning_when_content_changed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A fast return with changed content is a normal quick edit, not a
        footgun - the edit was captured, so no warning.
        """
        import subprocess

        from aimbat._cli.common._parameters import open_in_editor

        monkeypatch.setenv("EDITOR", "fake-editor")

        def _fake_run(
            args: list[str], check: bool
        ) -> "subprocess.CompletedProcess[str]":
            with open(args[-1], "w", encoding="utf-8") as f:
                f.write("edited content")
            return subprocess.CompletedProcess(args, 0)

        monkeypatch.setattr("subprocess.run", _fake_run)
        elapsed = iter([0.0, 0.2])
        monkeypatch.setattr("time.monotonic", lambda: next(elapsed))
        warning = MagicMock()
        monkeypatch.setattr("aimbat.logger.logger.warning", warning)

        result = open_in_editor("original content")

        assert result == "edited content"
        warning.assert_not_called()
