"""Integration tests for the AimbatNote model's single-parent constraint."""

import uuid
from datetime import UTC

import pytest
from pandas import Timestamp
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from aimbat.models import AimbatEvent, AimbatNote, AimbatStation


def _make_station(session: Session) -> AimbatStation:
    sta = AimbatStation(
        name="AAK",
        network="II",
        location="00",
        channel="BHZ",
        latitude=42.63,
        longitude=74.49,
    )
    session.add(sta)
    session.flush()
    return sta


def _make_event(session: Session) -> AimbatEvent:
    ev = AimbatEvent(
        time=Timestamp("2010-02-27T06:34:14", tz=UTC),
        latitude=-36.12,
        longitude=-72.90,
    )
    session.add(ev)
    session.flush()
    return ev


class TestAimbatNoteExactlyOneParent:
    """The check constraint holds a note to exactly one parent."""

    def test_note_with_event_parent_is_valid(self, patched_session: Session) -> None:
        ev = _make_event(patched_session)
        note = AimbatNote.model_validate({"content": "event note", "event_id": ev.id})
        patched_session.add(note)
        patched_session.commit()

    def test_note_with_station_parent_is_valid(self, patched_session: Session) -> None:
        sta = _make_station(patched_session)
        note = AimbatNote.model_validate(
            {"content": "station note", "station_id": sta.id}
        )
        patched_session.add(note)
        patched_session.commit()

    def test_db_constraint_rejects_two_parents(self, patched_session: Session) -> None:
        note = AimbatNote.model_validate(
            {
                "content": "two parents",
                "event_id": uuid.uuid4(),
                "station_id": uuid.uuid4(),
            }
        )
        patched_session.add(note)
        with pytest.raises(IntegrityError):
            patched_session.flush()

    def test_db_constraint_rejects_no_parent(self, patched_session: Session) -> None:
        note = AimbatNote.model_validate({"content": "orphan note"})
        patched_session.add(note)
        with pytest.raises(IntegrityError):
            patched_session.flush()


class TestAimbatNoteOnePerParent:
    """At most one note may exist per parent record (per-FK partial unique index)."""

    def test_second_note_for_same_event_is_rejected(
        self, patched_session: Session
    ) -> None:
        ev = _make_event(patched_session)
        patched_session.add(AimbatNote(content="first", event_id=ev.id))
        patched_session.flush()

        patched_session.add(AimbatNote(content="second", event_id=ev.id))
        with pytest.raises(IntegrityError):
            patched_session.flush()

    def test_notes_for_different_parents_are_allowed(
        self, patched_session: Session
    ) -> None:
        ev = _make_event(patched_session)
        sta = _make_station(patched_session)

        patched_session.add(AimbatNote(content="event note", event_id=ev.id))
        patched_session.add(AimbatNote(content="station note", station_id=sta.id))
        patched_session.commit()

    def test_notes_for_two_events_are_allowed(self, patched_session: Session) -> None:
        ev1 = _make_event(patched_session)
        ev2 = AimbatEvent(
            time=Timestamp("2011-03-11T05:46:24", tz=UTC),
            latitude=38.3,
            longitude=142.4,
        )
        patched_session.add(ev2)
        patched_session.flush()

        patched_session.add(AimbatNote(content="note 1", event_id=ev1.id))
        patched_session.add(AimbatNote(content="note 2", event_id=ev2.id))
        patched_session.commit()
