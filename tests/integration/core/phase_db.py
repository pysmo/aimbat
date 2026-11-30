"""An in-memory project database and record builders for the phase model.

Builds its database from the models, so tests using it do not depend on
the shared fixtures in `tests/conftest.py`.
"""

from collections.abc import Generator, Sequence
from pathlib import Path
from typing import Any

import pytest
from pandas import Timedelta, Timestamp
from sqlalchemy import Engine, event
from sqlmodel import Session, SQLModel, create_engine

from aimbat.io import DataType
from aimbat.models import (
    AimbatEvent,
    AimbatPick,
    AimbatSeismogram,
    AimbatStation,
)

T0 = Timestamp("2020-01-01T00:00:00", tz="UTC")
DELTA = Timedelta(seconds=0.1)


@pytest.fixture
def db() -> Generator[Engine]:
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _foreign_keys_on(dbapi_connection: Any, _: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    SQLModel.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def session(db: Engine) -> Generator[Session]:
    with Session(db) as session:
        yield session


def make_event(session: Session, time: Timestamp = T0) -> AimbatEvent:
    ev = AimbatEvent.model_validate({"time": time, "latitude": 0.0, "longitude": 0.0})
    session.add(ev)
    session.flush()
    return ev


def make_seismogram(
    session: Session, ev: AimbatEvent, name: str, channel: str = "BHZ"
) -> AimbatSeismogram:
    station = AimbatStation.model_validate(
        {
            "name": name,
            "network": "XX",
            "location": "",
            "channel": channel,
            "latitude": 0.0,
            "longitude": 0.0,
        }
    )
    session.add(station)
    session.flush()
    seismogram = AimbatSeismogram.model_validate(
        {
            "begin_time": T0,
            "delta": DELTA,
            "event_id": ev.id,
            "station_id": station.id,
        }
    )
    session.add(seismogram)
    session.flush()
    return seismogram


def make_pick(
    session: Session,
    seismogram: AimbatSeismogram,
    phase_name: str = "P",
    seconds: float = 60.0,
) -> AimbatPick:
    pick = AimbatPick.model_validate(
        {
            "seismogram_id": seismogram.id,
            "phase_name": phase_name,
            "time": T0 + Timedelta(seconds=seconds),
        }
    )
    session.add(pick)
    session.flush()
    return pick


def add_sac_seismograms(
    session: Session, paths: Sequence[Path]
) -> list[AimbatSeismogram]:
    """Import SAC files with their labelled picks, returning their seismograms."""
    from aimbat.core import add_data_to_project

    report = add_data_to_project(session, paths, DataType.SAC)
    return [session.get_one(AimbatSeismogram, s.seismogram_id) for s in report.sources]
