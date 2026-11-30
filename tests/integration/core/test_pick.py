"""Dumping and deleting initial picks with `aimbat.core`."""

import uuid
from collections import Counter
from uuid import UUID

import pytest
from sqlalchemy import Engine
from sqlalchemy.exc import NoResultFound
from sqlmodel import Session, select

from aimbat.core import delete_pick, dump_pick_summary, dump_pick_table
from aimbat.models import (
    AimbatEvent,
    AimbatPick,
    AimbatSeismogram,
    AimbatSeismogramParameters,
)


def test_dump_by_event(loaded_session: Session) -> None:
    event = loaded_session.exec(select(AimbatEvent)).first()
    assert event is not None
    expected = {
        str(p.id)
        for p in loaded_session.exec(
            select(AimbatPick)
            .join(AimbatSeismogram)
            .where(AimbatSeismogram.event_id == event.id)
        ).all()
    }
    dumped = dump_pick_table(loaded_session, event_id=event.id)
    assert {row["id"] for row in dumped} == expected
    assert len(dump_pick_table(loaded_session)) > len(expected)


def test_read_model_names_the_station(loaded_session: Session) -> None:
    rows = dump_pick_table(loaded_session, from_read_model=True)
    pick = loaded_session.get_one(AimbatPick, UUID(rows[0]["id"]))
    station = pick.seismogram.station
    assert rows[0]["name"] == f"{station.network}.{station.name}"
    assert rows[0]["channel"] == station.channel
    assert rows[0]["phase_name"] == pick.phase_name
    assert rows[0]["seismogram_id"] == str(pick.seismogram_id)


def test_sorted_by_station_channel_phase_and_time(loaded_session: Session) -> None:
    keys = []
    for row in dump_pick_table(loaded_session):
        pick = loaded_session.get_one(AimbatPick, UUID(row["id"]))
        station = pick.seismogram.station
        keys.append(
            (
                station.network,
                station.name,
                station.location,
                station.channel,
                pick.phase_name,
                pick.time,
            )
        )
    assert keys == sorted(keys)


def test_delete_removes_only_the_pick(phased_engine: Engine) -> None:
    with Session(phased_engine) as session:
        pick = session.exec(select(AimbatPick)).first()
        assert pick is not None
        pick_id, seismogram_id = pick.id, pick.seismogram_id
        members = session.exec(select(AimbatSeismogramParameters)).all()
        before = [m.model_dump() for m in members]
        assert any(m.seismogram_id == seismogram_id for m in members)

        delete_pick(session, pick_id)

        assert session.get(AimbatPick, pick_id) is None
        assert session.get(AimbatSeismogram, seismogram_id) is not None
        after = session.exec(select(AimbatSeismogramParameters)).all()
        assert [m.model_dump() for m in after] == before


def test_delete_unknown_id(loaded_session: Session) -> None:
    before = len(loaded_session.exec(select(AimbatPick)).all())
    with pytest.raises(NoResultFound):
        delete_pick(loaded_session, uuid.uuid4())
    assert len(loaded_session.exec(select(AimbatPick)).all()) == before


def _summary(
    session: Session, event_id: UUID | None = None
) -> dict[tuple[UUID, str, str], tuple[int, int]]:
    rows = dump_pick_summary(session, event_id=event_id)
    return {
        (UUID(r["event_id"]), r["phase_name"], r["component"]): (
            r["picked"],
            r["seismograms"],
        )
        for r in rows
    }


class TestPickSummary:
    def test_counts_per_phase_name_and_component(self, loaded_session: Session) -> None:
        seismograms = loaded_session.exec(select(AimbatSeismogram)).all()
        on_component = Counter((s.event_id, s.station.component) for s in seismograms)
        picked = Counter(
            (s.event_id, p.phase_name, s.station.component)
            for s in seismograms
            for p in s.picks
        )
        expected = {
            key: (count, on_component[key[0], key[2]]) for key, count in picked.items()
        }
        assert _summary(loaded_session) == expected

    def test_a_deleted_pick_lowers_the_count(self, loaded_session: Session) -> None:
        pick = loaded_session.exec(select(AimbatPick)).first()
        assert pick is not None
        seismogram = pick.seismogram
        key = (seismogram.event_id, pick.phase_name, seismogram.station.component)
        picked, total = _summary(loaded_session)[key]

        delete_pick(loaded_session, pick.id)

        assert _summary(loaded_session).get(key, (0, total)) == (picked - 1, total)

    def test_by_event_sorted(self, loaded_session: Session) -> None:
        events = loaded_session.exec(select(AimbatEvent)).all()
        event = events[0]
        summary = _summary(loaded_session, event.id)
        assert summary
        assert {key[0] for key in summary} == {event.id}

        times = {e.id: e.time for e in events}
        rows = dump_pick_summary(loaded_session)
        keys = [
            (times[UUID(r["event_id"])], r["phase_name"], r["component"]) for r in rows
        ]
        assert keys == sorted(keys)
