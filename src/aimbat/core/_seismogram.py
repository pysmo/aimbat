"""Query and delete seismograms, and set the processing state of phase members."""

from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from pandas import Timestamp
from sqlalchemy.exc import NoResultFound
from sqlalchemy.orm import selectinload
from sqlmodel import Session, col, select

from aimbat.logger import logger
from aimbat.models import (
    AimbatPhase,
    AimbatPick,
    AimbatSeismogram,
    AimbatSeismogramParameters,
    AimbatSeismogramParametersBase,
    AimbatSeismogramParametersRead,
    AimbatSeismogramRead,
)
from aimbat.types import SeismogramParameter
from aimbat.utils import check_field_name_flags, dump_models, rel

from ._session import flush_deletes
from ._validity import Validity

__all__ = [
    "NoInitialPickError",
    "delete_seismogram",
    "dump_seismogram_parameter_table",
    "dump_seismogram_table",
    "reset_seismogram_parameters",
    "set_seismogram_parameters",
    "set_seismogram_picks",
]


def delete_seismogram(session: Session, seismogram_id: UUID) -> None:
    """Delete a seismogram, with its initial picks and its parameters in every phase.

    Args:
        session: Database session.
        seismogram_id: Seismogram ID.

    Raises:
        NoResultFound: If no seismogram with the given ID is found.
    """

    logger.info(f"Deleting seismogram {seismogram_id}.")

    seismogram = session.get(AimbatSeismogram, seismogram_id)
    if seismogram is None:
        raise NoResultFound(f"No AimbatSeismogram found with {seismogram_id=}")

    session.delete(seismogram)
    flush_deletes(session)


def dump_seismogram_table(
    session: Session,
    from_read_model: bool = False,
    by_alias: bool = False,
    by_title: bool = False,
    exclude: set[str] | None = None,
    event_id: UUID | None = None,
) -> list[dict[str, Any]]:
    """Dump the seismograms, as observations, to a json serialisable list of dicts.

    Args:
        session: Database session.
        from_read_model: Whether to dump from the read model (True) or the ORM model.
        by_alias: Whether to use serialisation aliases for the field names in the output.
        by_title: Whether to use titles for the field names in the output (only
            applicable when from_read_model is True). Mutually exclusive with by_alias.
        exclude: Set of field names to exclude from the output.
        event_id: Event whose seismograms to dump. All events if `None`.

    Returns:
        List of dicts representing the seismograms, built from the read
        model when `from_read_model` is True or from the ORM model otherwise.

    Raises:
        ValueError: If both `by_alias` and `by_title` are True.
        ValueError: If `by_title` is True but `from_read_model` is False.
    """
    logger.debug("Dumping AIMBAT seismogram table to json.")

    check_field_name_flags(by_alias, by_title, from_read_model)

    statement = select(AimbatSeismogram)
    if event_id is not None:
        statement = statement.where(AimbatSeismogram.event_id == event_id)
    statement = statement.options(
        selectinload(rel(AimbatSeismogram.event)),
        selectinload(rel(AimbatSeismogram.picks)),
    )

    seismograms = session.exec(statement).all()

    if from_read_model:
        seismogram_reads = [
            AimbatSeismogramRead.from_seismogram(s, session=session)
            for s in seismograms
        ]
        return dump_models(
            seismogram_reads,
            AimbatSeismogramRead,
            by_alias=by_alias,
            by_title=by_title,
            exclude=exclude,
        )

    return dump_models(
        seismograms, AimbatSeismogram, by_alias=by_alias, exclude=exclude
    )


def _members(
    session: Session, phase_id: UUID, seismogram_ids: Sequence[UUID]
) -> list[AimbatSeismogramParameters]:
    """The seismogram parameters of the given members of a phase.

    Raises:
        NoResultFound: If the phase does not exist, or a seismogram is not
            one of its members.
    """
    if session.get(AimbatPhase, phase_id) is None:
        raise NoResultFound(f"No AimbatPhase found with {phase_id=}")
    ids = list(dict.fromkeys(seismogram_ids))
    members = session.exec(
        select(AimbatSeismogramParameters)
        .where(col(AimbatSeismogramParameters.phase_id) == phase_id)
        .where(col(AimbatSeismogramParameters.seismogram_id).in_(ids))
    ).all()
    found = {member.seismogram_id for member in members}
    missing = [i for i in ids if i not in found]
    if missing:
        raise NoResultFound(
            f"Not a member of phase {phase_id}: " + ", ".join(map(str, missing))
        )
    return list(members)


class NoInitialPickError(ValueError):
    """Raised when select or flip is set on members without an initial pick of the phase.

    Attributes:
        seismogram_ids: Seismograms of the members without an initial pick.
    """

    def __init__(self, phase_name: str, seismogram_ids: Sequence[UUID]) -> None:
        self.seismogram_ids = list(seismogram_ids)
        super().__init__(
            "Select and flip have no effect on members without an initial pick of "
            + f"{phase_name}: "
            + ", ".join(map(str, self.seismogram_ids))
        )


def _check_initial_picks(
    session: Session, phase_id: UUID, members: Sequence[AimbatSeismogramParameters]
) -> None:
    """Check that the given members of a phase have an initial pick of it.

    Raises:
        NoInitialPickError: If a member has no initial pick of the phase.
    """
    if not members:
        return
    phase = session.get_one(AimbatPhase, phase_id)
    picked = set(
        session.exec(
            select(AimbatPick.seismogram_id)
            .where(col(AimbatPick.phase_name) == phase.name)
            .where(
                col(AimbatPick.seismogram_id).in_([m.seismogram_id for m in members])
            )
        ).all()
    )
    missing = [m.seismogram_id for m in members if m.seismogram_id not in picked]
    if missing:
        raise NoInitialPickError(phase.name, missing)


def _update_members(
    session: Session,
    phase_id: UUID,
    updates: Mapping[UUID, Mapping[str, Timestamp | bool | str | None]],
    *,
    require_initial_pick: bool = False,
) -> None:
    """Apply per-member parameter updates after validating all of them.

    With `require_initial_pick`, every member must have an initial pick of
    the phase.
    """
    members = _members(session, phase_id, list(updates))
    if require_initial_pick:
        _check_initial_picks(session, phase_id, members)
    validated = [
        (
            member,
            AimbatSeismogramParametersBase.model_validate(
                member, update=dict(updates[member.seismogram_id])
            ),
        )
        for member in members
        if updates[member.seismogram_id]
    ]
    for member, parameters in validated:
        for name in updates[member.seismogram_id]:
            setattr(member, name, getattr(parameters, name))
        session.add(member)
    session.flush()


def set_seismogram_parameters(
    session: Session,
    phase_id: UUID,
    seismogram_ids: Sequence[UUID],
    values: Mapping[SeismogramParameter, Timestamp | bool | str],
) -> None:
    """Set the same parameter values on several members of a phase at once.

    Every member and value is checked before anything changes, so an unknown
    ID or an invalid value leaves all members as they were. Select and flip
    are refused for members without an initial pick of the phase, since
    alignment leaves those members out.

    Args:
        session: Database session.
        phase_id: Phase of the members.
        seismogram_ids: Seismograms of the members to update. Duplicates are
            ignored. An empty sequence is a no-op.
        values: New value for each parameter, keyed by parameter name. An
            empty mapping is a no-op.

    Raises:
        NoResultFound: If the phase does not exist, or a seismogram is not one
            of its members.
        NoInitialPickError: If `values` sets select or flip and a member has
            no initial pick of the phase.
        ValidationError: If any value fails Pydantic validation.
    """
    updates = {str(name): value for name, value in values.items()}
    logger.debug(
        f"Setting {updates} for {len(seismogram_ids)} member(s) of phase {phase_id}."
    )
    _update_members(
        session,
        phase_id,
        dict.fromkeys(seismogram_ids, updates),
        require_initial_pick=bool(
            updates.keys() & {SeismogramParameter.SELECT, SeismogramParameter.FLIP}
        ),
    )


def set_seismogram_picks(
    session: Session, phase_id: UUID, picks: Mapping[UUID, Timestamp]
) -> None:
    """Set the refined pick of several members of a phase, each to its own value.

    Every member and pick is checked before anything changes, so an unknown
    ID or an invalid pick leaves all members as they were.

    Args:
        session: Database session.
        phase_id: Phase of the members.
        picks: New refined pick, keyed by seismogram ID. An empty mapping is
            a no-op.

    Raises:
        NoResultFound: If the phase does not exist, or a seismogram is not one
            of its members.
        ValidationError: If any pick fails Pydantic validation.
    """
    logger.debug(f"Setting refined picks of {len(picks)} member(s).")
    _update_members(
        session,
        phase_id,
        {
            seismogram_id: {str(SeismogramParameter.REFINED_PICK): pick}
            for seismogram_id, pick in picks.items()
        },
    )


def reset_seismogram_parameters(
    session: Session, phase_id: UUID, seismogram_ids: Sequence[UUID]
) -> None:
    """Reset the parameters of members of a phase to their default values.

    Every field of `AimbatSeismogramParametersBase` is reset, the refined
    pick included.

    Args:
        session: Database session.
        phase_id: Phase of the members.
        seismogram_ids: Seismograms of the members to reset.

    Raises:
        NoResultFound: If the phase does not exist, or a seismogram is not one
            of its members.
    """
    logger.info(f"Resetting parameters of {len(seismogram_ids)} member(s).")
    defaults = AimbatSeismogramParametersBase().model_dump()
    _update_members(session, phase_id, dict.fromkeys(seismogram_ids, defaults))


def dump_seismogram_parameter_table(
    session: Session,
    phase_id: UUID | None = None,
    from_read_model: bool = False,
    by_alias: bool = False,
    by_title: bool = False,
    exclude: set[str] | None = None,
    event_id: UUID | None = None,
) -> list[dict[str, Any]]:
    """Dump the members of one phase, of an event's phases, or of every phase.

    From the read model, quality values are included only while they are
    valid for the current parameters.

    Args:
        session: Database session.
        phase_id: Phase whose members to dump.
        from_read_model: Whether to dump from the read model (True) or the ORM model.
        by_alias: Whether to use serialisation aliases for the field names in the output.
        by_title: Whether to use titles for the field names in the output (only
            applicable when from_read_model is True). Mutually exclusive with by_alias.
        exclude: Set of field names to exclude from the output.
        event_id: Event whose phases' members to dump.

    Returns:
        List of dicts, one per member of a phase.

    Raises:
        NoResultFound: If `phase_id` is given and the phase does not exist.
        ValueError: If both `by_alias` and `by_title` are True.
        ValueError: If `by_title` is True but `from_read_model` is False.
    """
    logger.debug(f"Dumping the members of {phase_id=} and {event_id=} to json.")

    check_field_name_flags(by_alias, by_title, from_read_model)

    if phase_id is not None and session.get(AimbatPhase, phase_id) is None:
        raise NoResultFound(f"No AimbatPhase found with {phase_id=}")

    statement = select(AimbatSeismogramParameters).options(
        selectinload(rel(AimbatSeismogramParameters.seismogram)),
        selectinload(rel(AimbatSeismogramParameters.phase)).selectinload(
            rel(AimbatPhase.event)
        ),
        selectinload(rel(AimbatSeismogramParameters.quality)),
    )
    if phase_id is not None:
        statement = statement.where(AimbatSeismogramParameters.phase_id == phase_id)
    if event_id is not None:
        statement = statement.join(AimbatPhase).where(
            col(AimbatPhase.event_id) == event_id
        )
    members = session.exec(statement).all()

    if not from_read_model:
        return dump_models(
            members, AimbatSeismogramParameters, by_alias=by_alias, exclude=exclude
        )

    phases = {member.phase_id: member.phase for member in members}
    validity = Validity.read(session, list(phases))
    picks = {
        (phase_id, pick.seismogram_id): pick.time
        for phase_id, pick in session.exec(
            select(AimbatSeismogramParameters.phase_id, AimbatPick)
            .join(
                AimbatPick,
                col(AimbatPick.seismogram_id)
                == col(AimbatSeismogramParameters.seismogram_id),
            )
            .join(
                AimbatPhase,
                (col(AimbatPhase.id) == col(AimbatSeismogramParameters.phase_id))
                & (col(AimbatPhase.name) == col(AimbatPick.phase_name)),
            )
            .where(col(AimbatSeismogramParameters.phase_id).in_(list(phases)))
        ).all()
    }
    reads = [
        AimbatSeismogramParametersRead.from_parameters(
            member,
            picks.get((member.phase_id, member.seismogram_id)),
            validity,
            session=session,
        )
        for member in members
    ]
    return dump_models(
        reads,
        AimbatSeismogramParametersRead,
        by_alias=by_alias,
        by_title=by_title,
        exclude=exclude,
    )
