"""Functional tests for the AIMBAT interactive shell.

`_check_iccs` is tested in-process. The REPL itself is exercised via
subprocess with piped stdin.
"""

import io
import os
import subprocess
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest
from cli_support import worker_logfile
from rich.console import Console
from sqlalchemy import Engine

from aimbat._cli.shell import _check_iccs

# ---------------------------------------------------------------------------
# Local fixture — subprocess with stdin support
# ---------------------------------------------------------------------------


@pytest.fixture()
def shell_subprocess(
    db_path: Path,
) -> Callable[[str], subprocess.CompletedProcess[str]]:
    """Run ``aimbat shell`` as a subprocess with stdin piped in.

    Args:
        db_path: Path to the temporary project database file.

    Returns:
        A callable that accepts stdin text and returns the completed process.
    """

    def _run(stdin: str) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["AIMBAT_DB_URL"] = f"sqlite+pysqlite:///{db_path}"
        env["AIMBAT_LOGFILE"] = worker_logfile()
        env["COLUMNS"] = "1000"
        return subprocess.run(
            ["uv", "run", "aimbat", "shell"],
            input=stdin,
            capture_output=True,
            text=True,
            env=env,
        )

    return _run


# ===========================================================================
# _check_iccs
# ===========================================================================


@pytest.mark.cli
class TestCheckIccs:
    @pytest.mark.parametrize("component", ["z", ""])
    def test_component_from_the_environment(
        self,
        loaded_engine: Engine,
        cli: Callable[[str | list[str]], None],
        event_id: str,
        monkeypatch: pytest.MonkeyPatch,
        component: str,
    ) -> None:
        """`DEFAULT_COMPONENT` is read as the commands read it."""
        cli(f"phase add P Z --event-id {event_id}")
        monkeypatch.setenv("DEFAULT_COMPONENT", component)
        console = Console(file=io.StringIO())

        bound = _check_iccs(console, None, startup=True, event_id=uuid.UUID(event_id))

        assert bound is not None


# ===========================================================================
# Shell subprocess (integration)
# ===========================================================================


@pytest.mark.slow
@pytest.mark.cli
class TestShellSubprocess:
    """Integration tests for the shell REPL started as a real subprocess."""

    def test_exits_cleanly_on_exit_command(
        self,
        aimbat_subprocess: Callable[[Sequence[str]], subprocess.CompletedProcess[str]],
        shell_subprocess: Callable[[str], subprocess.CompletedProcess[str]],
    ) -> None:
        """Shell exits with code 0 when the user types 'exit'."""
        aimbat_subprocess(["project", "create"])
        result = shell_subprocess("exit\n")
        assert result.returncode == 0, result.stderr

    def test_exits_cleanly_on_eof(
        self,
        aimbat_subprocess: Callable[[Sequence[str]], subprocess.CompletedProcess[str]],
        shell_subprocess: Callable[[str], subprocess.CompletedProcess[str]],
    ) -> None:
        """Shell exits cleanly when stdin is closed (simulates Ctrl+D)."""
        aimbat_subprocess(["project", "create"])
        result = shell_subprocess("")
        assert result.returncode == 0, result.stderr

    def test_executes_command(
        self,
        aimbat_subprocess: Callable[[Sequence[str]], subprocess.CompletedProcess[str]],
        shell_subprocess: Callable[[str], subprocess.CompletedProcess[str]],
    ) -> None:
        """Commands typed in the shell produce output."""
        aimbat_subprocess(["project", "create"])
        result = shell_subprocess("project info\nexit\n")
        assert result.returncode == 0, result.stderr
        assert "Project Info" in result.stdout

    def test_unknown_command_does_not_crash(
        self,
        aimbat_subprocess: Callable[[Sequence[str]], subprocess.CompletedProcess[str]],
        shell_subprocess: Callable[[str], subprocess.CompletedProcess[str]],
    ) -> None:
        """An unrecognised command is ignored; the shell keeps running."""
        aimbat_subprocess(["project", "create"])
        result = shell_subprocess("notacommand\nexit\n")
        assert result.returncode == 0, result.stderr

    def test_aimbat_prefix_stripped_and_command_runs(
        self,
        aimbat_subprocess: Callable[[Sequence[str]], subprocess.CompletedProcess[str]],
        shell_subprocess: Callable[[str], subprocess.CompletedProcess[str]],
    ) -> None:
        """Typing 'aimbat <command>' strips the prefix and still runs the command."""
        aimbat_subprocess(["project", "create"])
        result = shell_subprocess("aimbat project info\nexit\n")
        assert result.returncode == 0, result.stderr
        assert "Project Info" in result.stdout
        assert "Tip:" in result.stdout

    def test_event_switch_requires_no_db_write(
        self,
        aimbat_subprocess: Callable[[Sequence[str]], subprocess.CompletedProcess[str]],
        shell_subprocess: Callable[[str], subprocess.CompletedProcess[str]],
    ) -> None:
        """'event switch' without an ID resets to the DB default without error."""
        aimbat_subprocess(["project", "create"])
        result = shell_subprocess("event switch\nexit\n")
        assert result.returncode == 0, result.stderr

    def test_invalid_event_flag_does_not_crash(
        self,
        aimbat_subprocess: Callable[[Sequence[str]], subprocess.CompletedProcess[str]],
        shell_subprocess: Callable[[str], subprocess.CompletedProcess[str]],
    ) -> None:
        """The shell should not crash when an invalid --event is specified."""
        aimbat_subprocess(["project", "create"])
        # 'event list --event invalid' previously crashed the shell
        result = shell_subprocess("event list --event invalid\nexit\n")
        assert result.returncode == 0, result.stderr

        # Check for error in stdout OR stderr
        combined_output = result.stdout + result.stderr
        assert "Error" in combined_output

        # We want to ensure there is only ONE error panel (no double errors)
        assert combined_output.count("Error") == 1
