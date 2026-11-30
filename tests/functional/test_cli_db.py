"""Functional tests for the AIMBAT schema checks and upgrades on a real file.

Tests of `aimbat.db.engine` itself run in a subprocess, which configures the
engine from the environment at import.
"""

import os
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Sequence
from contextlib import closing
from pathlib import Path

import pytest
from cli_support import error_text
from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError

from aimbat.core import create_project


class TestMissingProject:
    """How the commands report a project that is missing or broken."""

    @pytest.mark.parametrize("command", ["db current", "db upgrade"])
    def test_no_project_is_reported(
        self, engine_from_file: Engine, cli: Callable[[str], None], command: str
    ) -> None:
        with pytest.raises(RuntimeError, match="No AIMBAT project found"):
            cli(command)

    def test_missing_unrelated_table_is_not_reported_as_no_project(
        self, engine_from_file: Engine, cli: Callable[[str], None]
    ) -> None:
        """Only a missing `aimbatevent` table means that no project exists."""
        create_project(engine_from_file)
        with engine_from_file.begin() as connection:
            connection.exec_driver_sql("DROP TABLE aimbatstation")

        with pytest.raises(OperationalError, match="no such table: aimbatstation"):
            cli("station list all")


@pytest.mark.slow
@pytest.mark.cli
class TestDbCommands:
    """Tests for `aimbat db upgrade`/`aimbat db current` against a real file."""

    def test_current_reports_a_revision_for_a_new_project(
        self,
        aimbat_subprocess: Callable[[Sequence[str]], subprocess.CompletedProcess[str]],
        db_path: Path,
    ) -> None:
        """A new project is stamped when it is created, so `db current` reports
        the stamped revision.
        """
        aimbat_subprocess(["project", "create"])
        with closing(sqlite3.connect(db_path)) as connection:
            (stamped,) = connection.execute(
                "SELECT version_num FROM alembic_version"
            ).fetchone()

        result = aimbat_subprocess(["db", "current"])

        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == stamped

    def test_upgrade_on_fresh_project_is_a_no_op(
        self,
        aimbat_subprocess: Callable[[Sequence[str]], subprocess.CompletedProcess[str]],
    ) -> None:
        """Verifies `db upgrade` succeeds cleanly on an already up-to-date project."""
        aimbat_subprocess(["project", "create"])
        result = aimbat_subprocess(["db", "upgrade"])
        assert result.returncode == 0, result.stderr

    def test_upgrade_then_current_reports_same_revision(
        self,
        aimbat_subprocess: Callable[[Sequence[str]], subprocess.CompletedProcess[str]],
    ) -> None:
        """Verifies the revision reported by `db current` is stable across an upgrade."""
        aimbat_subprocess(["project", "create"])
        before = aimbat_subprocess(["db", "current"])
        aimbat_subprocess(["db", "upgrade"])
        after = aimbat_subprocess(["db", "current"])
        assert before.stdout == after.stdout


@pytest.mark.slow
@pytest.mark.cli
class TestSchemaStaleness:
    """Every command refuses a project whose schema is out of date.

    Each `aimbat_subprocess` call is a fresh process, so the check runs
    independently for each command below.
    """

    def test_silent_when_up_to_date(
        self,
        aimbat_subprocess: Callable[[Sequence[str]], subprocess.CompletedProcess[str]],
    ) -> None:
        """A freshly created (and therefore immediately-stamped) project
        is never refused.
        """
        aimbat_subprocess(["project", "create"])
        result = aimbat_subprocess(["db", "current"])
        assert "run `aimbat db upgrade`" not in error_text(result.stderr)

    def test_fails_on_unstamped_database(
        self,
        aimbat_subprocess: Callable[[Sequence[str]], subprocess.CompletedProcess[str]],
        db_path: Path,
    ) -> None:
        """A database with no `alembic_version` table fails any command with
        advice to recreate the project, not to upgrade it.
        """
        aimbat_subprocess(["project", "create"])
        with closing(sqlite3.connect(db_path)) as connection, connection:
            connection.execute("DROP TABLE alembic_version")

        result = aimbat_subprocess(["event", "list"])

        assert result.returncode != 0
        assert "earlier development version of AIMBAT" in error_text(result.stderr)
        assert "aimbat project create" in error_text(result.stderr)
        assert "run `aimbat db upgrade`" not in error_text(result.stderr)

    def test_upgrade_fails_cleanly_on_unstamped_database(
        self,
        aimbat_subprocess: Callable[[Sequence[str]], subprocess.CompletedProcess[str]],
        db_path: Path,
    ) -> None:
        """`aimbat db upgrade` refuses a database with no version history."""
        aimbat_subprocess(["project", "create"])
        with closing(sqlite3.connect(db_path)) as connection, connection:
            connection.execute("DROP TABLE alembic_version")

        result = aimbat_subprocess(["db", "upgrade"])

        assert result.returncode != 0
        assert "earlier development version of AIMBAT" in error_text(result.stderr)
        assert "run `aimbat db upgrade`" not in error_text(result.stderr)

    def test_fails_on_unrecognised_revision(
        self,
        aimbat_subprocess: Callable[[Sequence[str]], subprocess.CompletedProcess[str]],
        db_path: Path,
    ) -> None:
        """A database stamped at a revision this installation doesn't
        recognise is refused with a message that does not tell the user to
        run `aimbat db upgrade`, which can't resolve an unknown revision.
        "Behind a known revision" isn't constructible with only a baseline;
        see `TestUpgradeAcrossRevisions` in
        `tests/integration/core/test_migrations.py`.
        """
        aimbat_subprocess(["project", "create"])
        with closing(sqlite3.connect(db_path)) as connection, connection:
            connection.execute(
                "UPDATE alembic_version SET version_num = 'not_a_real_revision'"
            )

        result = aimbat_subprocess(["event", "list"])

        assert result.returncode != 0
        assert "different version of AIMBAT" in error_text(result.stderr)
        assert "not_a_real_revision" in error_text(result.stderr)
        assert "run `aimbat db upgrade`" not in error_text(result.stderr)

    def test_current_reports_an_unrecognised_revision(
        self,
        aimbat_subprocess: Callable[[Sequence[str]], subprocess.CompletedProcess[str]],
        db_path: Path,
    ) -> None:
        """`aimbat db current` is not refused on a stale project."""
        aimbat_subprocess(["project", "create"])
        with closing(sqlite3.connect(db_path)) as connection, connection:
            connection.execute(
                "UPDATE alembic_version SET version_num = 'not_a_real_revision'"
            )

        result = aimbat_subprocess(["db", "current"])

        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "not_a_real_revision"

    def test_upgrade_fails_cleanly_on_unrecognised_revision(
        self,
        aimbat_subprocess: Callable[[Sequence[str]], subprocess.CompletedProcess[str]],
        db_path: Path,
    ) -> None:
        """`aimbat db upgrade` against an unrecognised revision must fail
        with a friendly, actionable error - not a raw Alembic "Can't locate
        revision" exception leaking straight to the user.
        """
        aimbat_subprocess(["project", "create"])
        with closing(sqlite3.connect(db_path)) as connection, connection:
            connection.execute(
                "UPDATE alembic_version SET version_num = 'not_a_real_revision'"
            )

        result = aimbat_subprocess(["db", "upgrade"])

        assert result.returncode != 0
        assert "different version of AIMBAT" in error_text(result.stderr)
        assert "Can't locate revision" not in error_text(result.stderr)

    def test_no_staleness_error_when_no_project_exists(
        self,
        aimbat_subprocess: Callable[[Sequence[str]], subprocess.CompletedProcess[str]],
    ) -> None:
        """No project at all should surface only the existing "run aimbat
        project create" error, not a staleness error.
        """
        result = aimbat_subprocess(["db", "current"])
        assert "run `aimbat db upgrade`" not in error_text(result.stderr)


@pytest.mark.slow
@pytest.mark.cli
class TestEngineRefusesStaleSchema:
    """`aimbat.db.engine` used directly, outside the CLI and the TUI."""

    def test_every_connection_is_refused_unless_allowed(self, db_path: Path) -> None:
        """Each connection raises, and `stale_schema_allowed` lets one through."""
        subprocess.run(
            [sys.executable, "-c", _SCRIPT.format(code="create_project(engine)")],
            check=True,
            env=_env(db_path),
        )
        with closing(sqlite3.connect(db_path)) as connection, connection:
            connection.execute("DROP TABLE alembic_version")

        result = subprocess.run(
            [sys.executable, "-c", _SCRIPT.format(code=_CONNECT_THREE_TIMES)],
            capture_output=True,
            text=True,
            env=_env(db_path),
        )

        assert result.returncode == 0, result.stderr
        assert result.stdout.split() == ["SchemaStaleError"] * 3 + ["allowed"]

    def test_a_project_going_stale_in_process_is_refused(self, db_path: Path) -> None:
        """A connection after the schema changes is refused, however many came before."""
        result = subprocess.run(
            [sys.executable, "-c", _SCRIPT.format(code=_GO_STALE_IN_PROCESS)],
            capture_output=True,
            text=True,
            env=_env(db_path),
        )

        assert result.returncode == 0, result.stderr
        assert result.stdout.split() == ["connected", "SchemaStaleError"]


@pytest.mark.slow
@pytest.mark.cli
class TestEngineConnections:
    """What every connection of `aimbat.db.engine` comes with."""

    def test_pragmas_are_set(self, db_path: Path) -> None:
        result = subprocess.run(
            [sys.executable, "-c", _SCRIPT.format(code=_PRINT_PRAGMAS)],
            capture_output=True,
            text=True,
            env=_env(db_path),
        )

        assert result.returncode == 0, result.stderr
        assert result.stdout.split() == ["1", "wal"]

    def test_missing_project_is_reported(self, db_path: Path) -> None:
        result = subprocess.run(
            [sys.executable, "-c", _SCRIPT.format(code=_QUERY_WITHOUT_PROJECT)],
            capture_output=True,
            text=True,
            env=_env(db_path),
        )

        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "RuntimeError"


@pytest.mark.slow
@pytest.mark.cli
class TestUpgradingAStaleProject:
    """The upgrade paths on `aimbat.db.engine`, against a project one revision behind.

    The project is created with AIMBAT's migrations, and the subprocess then
    runs with one empty revision added on top of them.
    """

    @pytest.fixture
    def stale_env(self, db_path: Path, tmp_path: Path) -> dict[str, str]:
        import aimbat._migrations
        from aimbat.core import get_head_revision

        migrations = tmp_path / "migrations"
        shutil.copytree(
            Path(aimbat._migrations.__file__).parent,
            migrations,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        (migrations / "versions" / f"{_NEW_REVISION}_empty.py").write_text(
            _EMPTY_REVISION.format(down=get_head_revision())
        )
        env = _env(db_path)
        subprocess.run(
            [sys.executable, "-c", _SCRIPT.format(code="create_project(engine)")],
            check=True,
            env=env,
        )
        env["TEST_MIGRATIONS_DIR"] = str(migrations)
        return env

    def test_db_upgrade(self, stale_env: dict[str, str]) -> None:
        result = _run_newer_release(_DB_UPGRADE, stale_env)

        assert result.stdout.split() == ["SchemaStaleError", _NEW_REVISION]

    def test_tui_upgrade_prompt(self, stale_env: dict[str, str]) -> None:
        result = _run_newer_release(_TUI_UPGRADE, stale_env)

        modal, after, revision = result.stdout.split()
        assert (modal, revision) == ("SchemaStaleModal", _NEW_REVISION)
        assert after != "SchemaStaleModal"


_SCRIPT = """
from aimbat.core import create_project
from aimbat.db import engine, stale_schema_allowed
{code}
"""

_GO_STALE_IN_PROCESS = """
import sqlite3
from contextlib import closing

create_project(engine)
for _ in range(2):
    with engine.connect():
        pass
print("connected")
with closing(sqlite3.connect(engine.url.database)) as connection, connection:
    connection.execute("DROP TABLE alembic_version")
try:
    with engine.connect():
        pass
except Exception as e:
    print(type(e).__name__)
"""

_PRINT_PRAGMAS = """
from sqlalchemy import text

with engine.connect() as connection:
    print(connection.execute(text("PRAGMA foreign_keys")).scalar())
    print(connection.execute(text("PRAGMA journal_mode")).scalar())
"""

_QUERY_WITHOUT_PROJECT = """
from sqlalchemy import text

try:
    with engine.connect() as connection:
        connection.execute(text("SELECT * FROM aimbatevent"))
except Exception as e:
    print(type(e).__name__)
"""

_NEW_REVISION = "ffffffffffff"

_EMPTY_REVISION = (
    f'revision = "{_NEW_REVISION}"\n'
    + 'down_revision = "{down}"\n'
    + "branch_labels = None\n"
    + "depends_on = None\n\n\n"
    + "def upgrade() -> None:\n    pass\n\n\n"
    + "def downgrade() -> None:\n    pass\n"
)

_NEWER_RELEASE = """
import os
import shutil
from pathlib import Path

from aimbat.core import _migrations

_migrations._migrations_dir = lambda: Path(os.environ["TEST_MIGRATIONS_DIR"])

from aimbat.core import get_current_revision
from aimbat.db import engine
{code}
print(get_current_revision(engine))
"""

_DB_UPGRADE = """
from aimbat.app import app

try:
    with engine.connect():
        pass
except Exception as e:
    print(type(e).__name__)
try:
    app(["db", "upgrade"])
except SystemExit as e:
    if e.code:
        raise
"""

_TUI_UPGRADE = """
import asyncio

from aimbat._tui.app import AimbatTUI


async def main() -> None:
    async with AimbatTUI().run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        print(type(pilot.app.screen).__name__)
        await pilot.press("u")
        await pilot.pause()
        print(type(pilot.app.screen).__name__)


asyncio.run(main())
"""


def _run_newer_release(
    code: str, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [sys.executable, "-c", _NEWER_RELEASE.format(code=code)],
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    return result


_CONNECT_THREE_TIMES = """
for _ in range(3):
    try:
        with engine.connect():
            pass
    except Exception as e:
        print(type(e).__name__)
with stale_schema_allowed(), engine.connect():
    print("allowed")
"""


def _env(db_path: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("AIMBAT_")}
    env["AIMBAT_DB_URL"] = f"sqlite+pysqlite:///{db_path}"
    env["AIMBAT_LOGFILE"] = str(db_path.with_suffix(".log"))
    return env
