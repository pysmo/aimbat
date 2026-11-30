"""Tests for reading and saving notes."""

import uuid

from project_db import make_event
from sqlmodel import Session

from aimbat.core import get_note_content, save_note


class TestNoteCore:
    """Tests for get_note_content and save_note at the core layer."""

    def test_get_note_content_returns_empty_string_when_no_note_exists(
        self, patched_session: Session
    ) -> None:
        """Verifies that get_note_content returns an empty string when no note exists.

        Args:
            patched_session: The database session.
        """
        result = get_note_content(patched_session, "event", uuid.uuid4())
        assert result == ""

    def test_save_note_creates_note_when_none_exists(
        self, patched_session: Session
    ) -> None:
        """Verifies that save_note creates a new note record when one does not yet exist.

        Args:
            patched_session: The database session.
        """
        ev = make_event(patched_session)
        assert get_note_content(patched_session, "event", ev.id) == ""

        save_note(patched_session, "event", ev.id, "initial content")

        assert get_note_content(patched_session, "event", ev.id) == "initial content"

    def test_save_note_updates_existing_note(self, patched_session: Session) -> None:
        """Verifies that save_note updates the content of an existing note.

        Args:
            patched_session: The database session.
        """
        ev = make_event(patched_session)
        save_note(patched_session, "event", ev.id, "first version")
        save_note(patched_session, "event", ev.id, "second version")

        assert get_note_content(patched_session, "event", ev.id) == "second version"

    def test_save_note_reports_no_race_when_content_matches_expected(
        self, patched_session: Session
    ) -> None:
        """No concurrent edit: expected_previous matches what's still there."""
        ev = make_event(patched_session)
        save_note(patched_session, "event", ev.id, "first version")

        raced = save_note(
            patched_session,
            "event",
            ev.id,
            "second version",
            expected_previous="first version",
        )

        assert raced is False
        assert get_note_content(patched_session, "event", ev.id) == "second version"

    def test_save_note_reports_race_when_content_changed_since_expected(
        self, patched_session: Session
    ) -> None:
        """A concurrent edit changed the note after expected_previous was read."""
        ev = make_event(patched_session)
        save_note(patched_session, "event", ev.id, "first version")
        save_note(patched_session, "event", ev.id, "concurrent edit")

        raced = save_note(
            patched_session,
            "event",
            ev.id,
            "second version",
            expected_previous="first version",
        )

        assert raced is True
        assert get_note_content(patched_session, "event", ev.id) == "second version"

    def test_save_note_reports_race_when_note_was_created_concurrently(
        self, patched_session: Session
    ) -> None:
        """expected_previous of "" (no note read) but one now exists."""
        ev = make_event(patched_session)
        save_note(patched_session, "event", ev.id, "concurrently created")

        raced = save_note(
            patched_session, "event", ev.id, "second version", expected_previous=""
        )

        assert raced is True

    def test_save_note_no_race_check_when_expected_previous_omitted(
        self, patched_session: Session
    ) -> None:
        """No expected_previous given: never reported as a race."""
        ev = make_event(patched_session)
        save_note(patched_session, "event", ev.id, "first version")
        save_note(patched_session, "event", ev.id, "concurrent edit")

        raced = save_note(patched_session, "event", ev.id, "second version")

        assert raced is False
