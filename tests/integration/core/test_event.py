"""Deleting events, and the event table."""

import uuid
from collections.abc import Callable

import pytest
from sqlalchemy import event as sa_event
from sqlalchemy.exc import NoResultFound
from sqlmodel import Session, select

from aimbat.core import add_phase, delete_event, dump_event_table
from aimbat.models import AimbatEvent, AimbatPhase, AimbatSeismogram


def _statements(session: Session, call: Callable[[], object]) -> list[str]:
    """Return the SQL statements `call` executes on the session's connection."""
    statements: list[str] = []

    def record(
        conn: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        statements.append(statement)

    bind = session.get_bind()
    sa_event.listen(bind, "before_cursor_execute", record)
    try:
        call()
    finally:
        sa_event.remove(bind, "before_cursor_execute", record)
    return statements


class TestDeleteEvent:
    def test_deletes_its_seismograms_and_phases(self, loaded_session: Session) -> None:
        event = loaded_session.exec(select(AimbatEvent)).first()
        assert event is not None
        add_phase(loaded_session, event.id, "P", "Z")
        event_id = event.id

        delete_event(loaded_session, event_id)

        assert loaded_session.get(AimbatEvent, event_id) is None
        assert not loaded_session.exec(
            select(AimbatSeismogram).where(AimbatSeismogram.event_id == event_id)
        ).all()
        assert not loaded_session.exec(select(AimbatPhase)).all()

    def test_unknown_event_raises(self, loaded_session: Session) -> None:
        with pytest.raises(NoResultFound):
            delete_event(loaded_session, uuid.uuid4())


class TestDumpEventTable:
    def test_orm_dump(self, loaded_session: Session) -> None:
        result = dump_event_table(loaded_session)
        assert result
        assert "id" in result[0]

    def test_read_model_counts(self, loaded_session: Session) -> None:
        event_id = loaded_session.exec(select(AimbatEvent.id)).first()
        assert event_id is not None
        add_phase(loaded_session, event_id, "P", "Z")
        rows = {
            row["id"]: row
            for row in dump_event_table(loaded_session, from_read_model=True)
        }
        row = rows[str(event_id)]
        assert row["seismogram_count"] > 0
        assert row["phase_count"] == 1
        assert row["snapshot_count"] == 1

    def test_read_model_by_alias(self, loaded_session: Session) -> None:
        result = dump_event_table(loaded_session, from_read_model=True, by_alias=True)
        assert "snapshotCount" in result[0]
        assert "snapshot_count" not in result[0]

    def test_read_model_counts_come_with_the_events(
        self, loaded_session: Session
    ) -> None:
        """The count columns are undeferred, not loaded per row."""
        statements = _statements(
            loaded_session,
            lambda: dump_event_table(loaded_session, from_read_model=True),
        )
        counting = [s for s in statements if "count(" in s.lower()]
        assert len(counting) == 1, "counts should come from the events query itself"

    def test_orm_dump_does_not_query_counts(self, loaded_session: Session) -> None:
        statements = _statements(
            loaded_session, lambda: dump_event_table(loaded_session)
        )
        assert not [s for s in statements if "count(" in s.lower()]
