"""Functions for querying and deleting initial picks."""

from collections import Counter
from typing import Any
from uuid import UUID

from sqlalchemy.exc import NoResultFound
from sqlalchemy.orm import selectinload
from sqlmodel import Session, col, select

from aimbat.logger import logger
from aimbat.models import (
    AimbatEvent,
    AimbatPick,
    AimbatPickRead,
    AimbatPickSummary,
    AimbatSeismogram,
    AimbatStation,
)
from aimbat.utils import check_field_name_flags, dump_models

from ._session import flush_deletes

__all__ = [
    "delete_pick",
    "dump_pick_summary",
    "dump_pick_table",
]


def delete_pick(session: Session, pick_id: UUID) -> None:
    """Delete an initial pick. Seismogram parameters are left as they are.

    Args:
        session: Database session.
        pick_id: ID of the pick to delete.

    Raises:
        NoResultFound: If no pick with the given ID is found.
    """
    logger.info(f"Deleting pick {pick_id}.")

    pick = session.get(AimbatPick, pick_id)
    if pick is None:
        raise NoResultFound(f"No AimbatPick found with {pick_id=}")

    session.delete(pick)
    flush_deletes(session)


def dump_pick_table(
    session: Session,
    from_read_model: bool = False,
    by_alias: bool = False,
    by_title: bool = False,
    exclude: set[str] | None = None,
    event_id: UUID | None = None,
) -> list[dict[str, Any]]:
    """Create a JSON serialisable list of dicts from the AimbatPick table data.

    Picks are sorted by station, channel, phase name and time.

    Args:
        session: Database session.
        from_read_model: Whether to dump from the read model (True) or the ORM model.
        by_alias: Whether to use serialisation aliases for the field names in the output.
        by_title: Whether to use titles for the field names in the output (only
            applicable when from_read_model is True). Mutually exclusive with by_alias.
        exclude: Set of field names to exclude from the output.
        event_id: Event whose picks to dump. All picks if `None`.

    Raises:
        ValueError: If both `by_alias` and `by_title` are True.
        ValueError: If `by_title` is True but `from_read_model` is False.
    """
    check_field_name_flags(by_alias, by_title, from_read_model)

    logger.debug("Dumping AIMBAT pick table to json.")

    statement = (
        select(AimbatPick)
        .join(AimbatSeismogram)
        .join(AimbatStation)
        .order_by(
            col(AimbatStation.network),
            col(AimbatStation.name),
            col(AimbatStation.location),
            col(AimbatStation.channel),
            col(AimbatPick.phase_name),
            col(AimbatPick.time),
        )
    )
    if event_id is not None:
        statement = statement.where(AimbatSeismogram.event_id == event_id)
    if from_read_model:
        statement = statement.options(
            selectinload(AimbatPick.seismogram).selectinload(  # type: ignore[arg-type]
                AimbatSeismogram.station  # type: ignore[arg-type]
            )
        )

    picks = session.exec(statement).all()

    if from_read_model:
        read_picks = [AimbatPickRead.from_pick(p, session=session) for p in picks]
        return dump_models(
            read_picks,
            AimbatPickRead,
            by_alias=by_alias,
            by_title=by_title,
            exclude=exclude,
        )

    return dump_models(picks, AimbatPick, by_alias=by_alias, exclude=exclude)


def dump_pick_summary(
    session: Session,
    by_alias: bool = False,
    by_title: bool = False,
    exclude: set[str] | None = None,
    event_id: UUID | None = None,
) -> list[dict[str, Any]]:
    """Count the seismograms with an initial pick, per phase name and component.

    Rows are sorted by event time, phase name and component.

    Args:
        session: Database session.
        by_alias: Whether to use serialisation aliases for the field names in the output.
        by_title: Whether to use titles for the field names in the output.
            Mutually exclusive with by_alias.
        exclude: Set of field names to exclude from the output.
        event_id: Event whose picks to count. All events if `None`.

    Raises:
        ValueError: If both `by_alias` and `by_title` are True.
    """
    check_field_name_flags(by_alias, by_title, True)

    logger.debug("Summarising AIMBAT picks.")

    statement = (
        select(AimbatSeismogram)
        .join(AimbatEvent)
        .order_by(col(AimbatEvent.time))
        .options(
            selectinload(AimbatSeismogram.station),  # type: ignore[arg-type]
            selectinload(AimbatSeismogram.picks),  # type: ignore[arg-type]
        )
    )
    if event_id is not None:
        statement = statement.where(AimbatSeismogram.event_id == event_id)

    events: dict[UUID, AimbatEvent] = {}
    on_component: Counter[tuple[UUID, str]] = Counter()
    picked: Counter[tuple[UUID, str, str]] = Counter()
    for seismogram in session.exec(statement).all():
        events.setdefault(seismogram.event_id, seismogram.event)
        component = seismogram.station.component
        on_component[seismogram.event_id, component] += 1
        for pick in seismogram.picks:
            picked[seismogram.event_id, pick.phase_name, component] += 1

    from aimbat.utils import uuid_shortener

    short_ids = {eid: uuid_shortener(session, e) for eid, e in events.items()}
    order = {eid: i for i, eid in enumerate(events)}
    rows = [
        AimbatPickSummary(
            event_id=eid,
            short_event_id=short_ids[eid],
            phase_name=name,
            component=component,
            picked=count,
            seismograms=on_component[eid, component],
        )
        for (eid, name, component), count in sorted(
            picked.items(), key=lambda item: (order[item[0][0]], *item[0][1:])
        )
    ]
    return dump_models(
        rows, AimbatPickSummary, by_alias=by_alias, by_title=by_title, exclude=exclude
    )
