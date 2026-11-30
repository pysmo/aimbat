"""Shared helpers for test project databases: an engine factory and record
builders.

The builders fill fields with placeholder values. Tests where the values
matter build their records themselves.
"""

from collections.abc import Sequence
from pathlib import Path

from pandas import Timedelta, Timestamp
from sqlalchemy import Engine, func
from sqlmodel import Session, SQLModel, create_engine, select

from aimbat.db import configure_engine
from aimbat.io import DataType
from aimbat.models import (
    AimbatEvent,
    AimbatPhase,
    AimbatPhaseParameters,
    AimbatPhaseQuality,
    AimbatPick,
    AimbatSeismogram,
    AimbatSeismogramParameters,
    AimbatSeismogramQuality,
    AimbatStation,
)

T0 = Timestamp("2020-01-01T00:00:00", tz="UTC")
DELTA = Timedelta(seconds=0.1)


def make_engine(url: str = "sqlite:///:memory:") -> Engine:
    """Create an engine with the connection handling of `aimbat.db.engine`.

    Args:
        url: The database URL, an in-memory database by default.

    Returns:
        The configured engine.
    """
    engine = create_engine(url, connect_args={"check_same_thread": False})
    configure_engine(engine)
    return engine


def first[T: SQLModel](session: Session, model: type[T]) -> T:
    """Return the first record of `model`, which has to exist."""
    record = session.exec(select(model)).first()
    assert record is not None, f"no {model.__name__} in the project"
    return record


def count(source: Session | Engine, model: type[SQLModel], **where: object) -> int:
    """Count the records of `model` whose fields equal the values in `where`.

    Args:
        source: A session, or an engine to open a session on.
        model: The table model to count.
        where: Field values the counted records have.
    """
    statement = select(func.count()).select_from(model).filter_by(**where)
    if isinstance(source, Session):
        return source.exec(statement).one()
    with Session(source) as session:
        return session.exec(statement).one()


def make_event(session: Session, time: Timestamp = T0) -> AimbatEvent:
    ev = AimbatEvent.model_validate({"time": time, "latitude": 0.0, "longitude": 0.0})
    session.add(ev)
    session.flush()
    return ev


def make_station(
    session: Session, name: str = "AAK", channel: str = "BHZ", location: str = ""
) -> AimbatStation:
    station = AimbatStation.model_validate(
        {
            "name": name,
            "network": "XX",
            "location": location,
            "channel": channel,
            "latitude": 0.0,
            "longitude": 0.0,
        }
    )
    session.add(station)
    session.flush()
    return station


def make_seismogram(
    session: Session,
    ev: AimbatEvent,
    name: str = "AAK",
    channel: str = "BHZ",
    *,
    station: AimbatStation | None = None,
) -> AimbatSeismogram:
    """Add a seismogram of `ev`, on `station` or on a new station."""
    if station is None:
        station = make_station(session, name, channel)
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


def make_phase(
    session: Session, ev: AimbatEvent, name: str = "P", component: str = "Z"
) -> AimbatPhase:
    """Add a phase with its parameters and quality, and no members."""
    phase = AimbatPhase(event_id=ev.id, name=name, component=component)
    phase.parameters = AimbatPhaseParameters()
    phase.quality = AimbatPhaseQuality()
    session.add(phase)
    session.flush()
    return phase


def make_member(
    session: Session, phase: AimbatPhase, seismogram: AimbatSeismogram
) -> AimbatSeismogramParameters:
    """Add `seismogram` to `phase`, with its quality."""
    params = AimbatSeismogramParameters(phase_id=phase.id, seismogram_id=seismogram.id)
    params.quality = AimbatSeismogramQuality()
    session.add(params)
    session.flush()
    return params


def add_sac_seismograms(
    session: Session, paths: Sequence[Path]
) -> list[AimbatSeismogram]:
    """Import SAC files with their labelled picks, returning their seismograms."""
    from aimbat.core import add_data_to_project

    report = add_data_to_project(session, paths, DataType.SAC)
    return [session.get_one(AimbatSeismogram, s.seismogram_id) for s in report.sources]
