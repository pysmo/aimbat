"""Database engine for the AIMBAT project file.

The engine is created from `Settings.db_url` (see `aimbat._config`), which
defaults to a SQLite database at `aimbat.db` in the current working directory.
The path can be overridden via environment variable or `.env` file:

```bash
AIMBAT_PROJECT=/path/to/project.db  # derives db_url automatically
AIMBAT_DB_URL=sqlite+pysqlite:///absolute/path/to/project.db  # explicit override
```

For SQLite connections, `PRAGMA foreign_keys=ON` is set automatically on every
new connection to enforce referential integrity. A project whose schema is not
at the latest revision is refused: every connection raises
`aimbat.core.SchemaStaleError`, whose message suggests `aimbat db upgrade` or
says that the project has to be recreated when it cannot be upgraded. Nothing
is changed automatically. Upgrading the project takes `stale_schema_allowed`.
"""

import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import cache

from sqlalchemy import Engine, event, make_url
from sqlalchemy.engine.interfaces import ExceptionContext
from sqlalchemy.pool import ConnectionPoolEntry
from sqlmodel import create_engine

from aimbat import settings
from aimbat.logger import logger

__all__ = ["configure_engine", "engine", "stale_schema_allowed"]

logger.debug(f"Initialising AIMBAT database engine with {settings.db_url=}.")

engine = create_engine(
    url=settings.db_url,
    echo=False,
    connect_args={
        "check_same_thread": False,
        "timeout": 30,
    }
    if make_url(settings.db_url).get_backend_name() == "sqlite"
    else {},
)
"""AIMBAT database engine."""


_SQLITE_PRAGMAS = [
    "PRAGMA foreign_keys=ON",
    "PRAGMA journal_mode=WAL",
]


def configure_engine(engine: Engine) -> None:
    """Give an engine the connection handling of the AIMBAT engine.

    For SQLite, every new connection gets the PRAGMAs in `_SQLITE_PRAGMAS`, a
    missing project is reported as a `RuntimeError`, and a project whose
    schema is out of date is refused. Other backends are left unchanged.

    Args:
        engine: The engine to configure.
    """
    if engine.name != "sqlite":
        return
    event.listen(engine, "connect", _set_sqlite_pragma)
    event.listen(engine, "handle_error", _handle_missing_schema)
    event.listen(engine, "checkout", _refuse_stale_schema)


def _set_sqlite_pragma(
    dbapi_connection: sqlite3.Connection, connection_record: ConnectionPoolEntry
) -> None:
    """Enable specific PRAGMAs for each new SQLite connection.

    Args:
        dbapi_connection: The raw DBAPI connection that was just opened.
        connection_record: The connection pool's record for the connection.
    """
    logger.debug(f"Configuring SQLite connection with: {', '.join(_SQLITE_PRAGMAS)}.")
    cursor = dbapi_connection.cursor()
    for pragma in _SQLITE_PRAGMAS:
        cursor.execute(pragma)
    cursor.close()


def _handle_missing_schema(exception_context: ExceptionContext) -> None:
    """Convert a missing AIMBAT table error to a user-friendly RuntimeError.

    Args:
        exception_context: SQLAlchemy's context for the error being handled.

    Raises:
        RuntimeError: If the original error indicates that no AIMBAT
            project exists at the configured database location.
    """
    if not exception_context.is_disconnect and "no such table: aimbatevent" in str(
        exception_context.original_exception
    ):
        raise RuntimeError(
            "No AIMBAT project found. Run: aimbat project create"
        ) from exception_context.original_exception


def _refuse_stale_schema(
    dbapi_connection: sqlite3.Connection,
    connection_record: ConnectionPoolEntry,
    connection_proxy: object,
) -> None:
    """Refuse a connection to a project whose schema is out of date.

    Has no effect if no AIMBAT project exists yet at the configured
    database location, or inside `stale_schema_allowed`.

    Raises:
        SchemaStaleError: If the schema is not at the latest revision.
    """
    if _stale_schema_allowed.get():
        return

    cursor = dbapi_connection.cursor()
    try:
        if cursor.execute("PRAGMA table_info(aimbatevent)").fetchall() == []:
            # No project: `_handle_missing_schema` reports it.
            return
        try:
            cursor.execute("SELECT version_num FROM alembic_version")
            row = cursor.fetchone()
            current_revision: str | None = row[0] if row else None
        except sqlite3.OperationalError:
            current_revision = None  # no version history
    finally:
        cursor.close()

    if current_revision is not None and current_revision == _head_revision():
        return

    from aimbat.core._migrations import _build_staleness_error

    error = _build_staleness_error(current_revision)
    if error is not None:
        logger.error(str(error))
        raise error


configure_engine(engine)


@cache
def _head_revision() -> str | None:
    """The latest revision of the installed migration scripts, read once."""
    from aimbat.core._migrations import get_head_revision

    return get_head_revision()


_stale_schema_allowed: ContextVar[bool] = ContextVar(
    "_stale_schema_allowed", default=False
)


@contextmanager
def stale_schema_allowed() -> Generator[None]:
    """Let `engine` connect to a project whose schema is out of date.

    For checking and upgrading the schema only.
    """
    token = _stale_schema_allowed.set(True)
    try:
        yield
    finally:
        _stale_schema_allowed.reset(token)
