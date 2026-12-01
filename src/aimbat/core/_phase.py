"""Create, select, update and delete phases, and own the parameters of their members.

A phase is one phase of one event on one component. Its members are the
seismograms of its event whose channel has its component. `phase add` and
the import of a new seismogram create the seismogram parameters of members
through `create_member_parameters`, the only function that creates them.
"""

from collections.abc import Mapping, Sequence
from typing import Any, Literal
from uuid import UUID

from pandas import Timedelta, Timestamp
from sqlalchemy import func
from sqlalchemy.exc import NoResultFound
from sqlalchemy.orm import selectinload
from sqlmodel import Session, col, select

from pysmo.tools.traveltime import is_standard_phase

from aimbat.logger import logger
from aimbat.models import (
    AimbatEvent,
    AimbatPhase,
    AimbatPhaseParameters,
    AimbatPhaseParametersBase,
    AimbatPhaseRead,
    AimbatPick,
    AimbatSeismogram,
    AimbatSeismogramParameters,
    AimbatStation,
    SeismogramQualityStats,
    phase_label,
    undefer_counts,
)
from aimbat.types import PhaseParameter
from aimbat.utils import check_field_name_flags, dump_models, rel

from ._session import flush_deletes
from ._snapshot import create_snapshot
from ._validity import Validity

__all__ = [
    "AmbiguousPhaseError",
    "add_phase",
    "create_member_parameters",
    "delete_phase",
    "dump_phase_parameter_table",
    "dump_phase_quality_table",
    "dump_phase_table",
    "get_completed_phases",
    "get_phase",
    "get_phase_quality",
    "get_phases",
    "initial_picks",
    "member_seismograms",
    "phase_name_warning",
    "resolve_phase",
    "set_phase_parameters",
    "toggle_phase_completed",
]


def phase_name_warning(name: str) -> str | None:
    """Return a warning if a phase name is not a standard phase name.

    Standard names are those of the IASPEI standard phase list
    ([`is_standard_phase`][pysmo.tools.traveltime.is_standard_phase]). Any
    valid phase name is accepted, and the warning only points out a name
    that may be a typo.

    Args:
        name: Phase name.

    Returns:
        The warning, or `None` for a standard phase name.
    """
    if is_standard_phase(name):
        return None
    return f"Phase name {name!r} is not in the IASPEI standard phase list."


class AmbiguousPhaseError(ValueError):
    """Raised when the name or component given selects several phases of an event.

    Attributes:
        labels: The phases selected, as `phase_label` shows them, sorted.
        by: What selects one of them: `"name"` or `"component"`.
    """

    def __init__(
        self,
        event_id: UUID,
        labels: Sequence[str],
        by: Literal["name", "component"] = "name",
    ) -> None:
        self.labels = tuple(sorted(labels))
        self.by = by
        super().__init__(
            f"Event {event_id} has phases {', '.join(self.labels)}. Select one "
            + f"by {by}."
        )


def resolve_phase(
    session: Session,
    event_id: UUID,
    name: str | None = None,
    component: str | None = None,
) -> AimbatPhase:
    """Return the phase of an event selected by name and component.

    With both given, the phase of that name on that component. With one,
    the event's only phase of that name, or on that component. With
    neither, the event's only phase.

    Args:
        session: Database session.
        event_id: ID of the event.
        name: Name of the phase.
        component: Component of the phase.

    Returns:
        The phase.

    Raises:
        NoResultFound: If the event does not exist, or no phase of it
            matches.
        AmbiguousPhaseError: If several phases of the event match.
    """
    if session.get(AimbatEvent, event_id) is None:
        raise NoResultFound(f"No event found with ID {event_id}.")
    phases = session.exec(
        select(AimbatPhase)
        .where(col(AimbatPhase.event_id) == event_id)
        .order_by(col(AimbatPhase.name), col(AimbatPhase.component))
    ).all()
    if not phases:
        raise NoResultFound(f"Event {event_id} has no phases.")
    matching = [
        p
        for p in phases
        if (name is None or p.name == name)
        and (component is None or p.component == component)
    ]
    if not matching:
        wanted = (
            phase_label(name, component)
            if name is not None and component is not None
            else repr(name)
            if name is not None
            else f"on component {component!r}"
        )
        known = ", ".join(phase_label(p.name, p.component) for p in phases)
        raise NoResultFound(
            f"Event {event_id} has no phase {wanted}. Its phases: {known}."
        )
    if len(matching) > 1:
        one_name = len({p.name for p in matching}) == 1
        by: Literal["name", "component"] = "component" if one_name else "name"
        raise AmbiguousPhaseError(
            event_id, [phase_label(p.name, p.component) for p in matching], by
        )
    return matching[0]


def get_phase(session: Session, phase_id: UUID) -> AimbatPhase:
    """Return the phase with the given ID.

    Raises:
        NoResultFound: If there is no such phase.
    """
    phase = session.get(AimbatPhase, phase_id)
    if phase is None:
        raise NoResultFound(f"No phase found with ID {phase_id}.")
    return phase


def member_seismograms(
    session: Session, event_id: UUID, component: str
) -> Sequence[AimbatSeismogram]:
    """The seismograms of an event whose channel has the given component.

    These are the members of the event's phases on that component.
    """
    return session.exec(
        select(AimbatSeismogram)
        .join(AimbatStation)
        .where(col(AimbatSeismogram.event_id) == event_id)
        .where(func.substr(col(AimbatStation.channel), 3, 1) == component)
    ).all()


def create_member_parameters(session: Session, phase: AimbatPhase) -> int:
    """Create default seismogram parameters for each member of a phase without them.

    The only function that creates seismogram parameters. Flushes, the
    caller commits.

    Args:
        session: Database session.
        phase: The phase.

    Returns:
        The number of seismogram parameters created.
    """
    existing = set(
        session.exec(
            select(AimbatSeismogramParameters.seismogram_id).where(
                col(AimbatSeismogramParameters.phase_id) == phase.id
            )
        ).all()
    )
    created = 0
    for seismogram in member_seismograms(session, phase.event_id, phase.component):
        if seismogram.id in existing:
            continue
        session.add(
            AimbatSeismogramParameters.model_validate(
                {"phase_id": phase.id, "seismogram_id": seismogram.id}
            )
        )
        created += 1
    session.flush()
    logger.debug(f"Created {created} seismogram parameters for phase {phase.id}.")
    return created


def initial_picks(session: Session, phase: AimbatPhase) -> dict[UUID, Timestamp]:
    """The initial pick of each member of a phase that has one, by seismogram ID."""
    picks = session.exec(
        select(AimbatPick)
        .join(
            AimbatSeismogramParameters,
            col(AimbatSeismogramParameters.seismogram_id)
            == col(AimbatPick.seismogram_id),
        )
        .where(col(AimbatSeismogramParameters.phase_id) == phase.id)
        .where(col(AimbatPick.phase_name) == phase.name)
    ).all()
    return {pick.seismogram_id: pick.time for pick in picks}


def add_phase(
    session: Session, event_id: UUID, name: str, component: str
) -> AimbatPhase:
    """Create a phase of an event, with seismogram parameters for each member.

    The phase gets default parameters, and an automatic snapshot of its
    starting state is taken. A name that `phase_name_warning` warns about is
    logged. Flushes, the caller commits.

    Args:
        session: Database session.
        event_id: ID of the event.
        name: Name of the phase.
        component: Component of the phase.

    Returns:
        The new phase.

    Raises:
        NoResultFound: If the event does not exist.
        ValidationError: If `name` or `component` is not valid.
        ValueError: If the event already has the phase, or has no seismogram
            on `component`.
    """
    logger.info(f"Adding phase {phase_label(name, component)} to event {event_id}.")

    if session.get(AimbatEvent, event_id) is None:
        raise NoResultFound(f"No event found with ID {event_id}.")
    phase = AimbatPhase.model_validate(
        {"event_id": event_id, "name": name, "component": component}
    )
    duplicate = session.exec(
        select(AimbatPhase)
        .where(col(AimbatPhase.event_id) == event_id)
        .where(col(AimbatPhase.name) == phase.name)
        .where(col(AimbatPhase.component) == phase.component)
    ).first()
    if duplicate is not None:
        raise ValueError(
            f"Event {event_id} already has phase "
            + f"{phase_label(phase.name, phase.component)}."
        )
    if not member_seismograms(session, event_id, phase.component):
        components = sorted(
            set(
                session.exec(
                    select(func.substr(col(AimbatStation.channel), 3, 1))
                    .join(AimbatSeismogram)
                    .where(col(AimbatSeismogram.event_id) == event_id)
                ).all()
            )
        )
        raise ValueError(
            f"Event {event_id} has no seismogram on component "
            + f"{phase.component!r}. Its components: {', '.join(components)}."
        )

    phase.parameters = AimbatPhaseParameters.model_validate({"phase_id": phase.id})
    session.add(phase)
    session.flush()
    create_member_parameters(session, phase)
    create_snapshot(session, phase, comment="Phase added", automatic=True)
    if (warning := phase_name_warning(phase.name)) is not None:
        logger.warning(warning)
    return phase


def delete_phase(session: Session, phase_id: UUID) -> None:
    """Delete a phase with its parameters, quality, member parameters and snapshots.

    Initial picks stay. Flushes, the caller commits.

    Args:
        session: Database session.
        phase_id: ID of the phase.

    Raises:
        NoResultFound: If there is no such phase.
    """
    logger.info(f"Deleting phase {phase_id}.")
    session.delete(get_phase(session, phase_id))
    flush_deletes(session)


def _phase_loads() -> tuple[Any, ...]:
    """Loader options for a phase's event, parameters, quality and members."""
    return (
        selectinload(rel(AimbatPhase.event)),
        selectinload(rel(AimbatPhase.parameters)),
        selectinload(rel(AimbatPhase.quality)),
        selectinload(rel(AimbatPhase.seismogram_parameters)).selectinload(
            rel(AimbatSeismogramParameters.quality)
        ),
    )


def get_phases(session: Session, event_id: UUID | None = None) -> Sequence[AimbatPhase]:
    """Get the phases of one event, or of every event.

    Args:
        session: Database session.
        event_id: Event whose phases to get. All events if `None`.

    Returns:
        Phases, ordered by event, name and component.
    """
    statement = select(AimbatPhase)
    if event_id is not None:
        statement = statement.where(col(AimbatPhase.event_id) == event_id)
    statement = statement.order_by(
        col(AimbatPhase.event_id), col(AimbatPhase.name), col(AimbatPhase.component)
    ).options(*_phase_loads())
    return session.exec(statement).all()


def get_completed_phases(session: Session) -> Sequence[AimbatPhase]:
    """Get the phases marked as completed."""
    return session.exec(
        select(AimbatPhase)
        .join(AimbatPhaseParameters)
        .where(col(AimbatPhaseParameters.completed).is_(True))
    ).all()


def toggle_phase_completed(session: Session, phase_id: UUID) -> bool:
    """Flip the `completed` flag of a phase.

    Args:
        session: Database session.
        phase_id: ID of the phase.

    Returns:
        The new value of the flag.

    Raises:
        NoResultFound: If there is no such phase.
    """
    phase = get_phase(session, phase_id)
    phase.parameters.completed = not phase.parameters.completed
    session.add(phase)
    session.flush()
    return phase.parameters.completed


def set_phase_parameters(
    session: Session,
    phase_id: UUID,
    values: Mapping[PhaseParameter, Timedelta | bool | float | int | str],
    *,
    validate_iccs: bool = False,
) -> None:
    """Set several parameters of a phase at once, validated as a group.

    The update is validated against the merged parameter state, so a
    combination of values that no single-field order could reach (a new
    `bandpass_fmin` above the old `bandpass_fmax` alongside the new
    `bandpass_fmax`) is accepted. Flushes, the caller commits.

    Args:
        session: Database session.
        phase_id: ID of the phase.
        values: New value for each parameter. An empty mapping is a no-op.
        validate_iccs: If True, attempt ICCS construction with the new values
            before storing them. Raises and leaves the session unchanged on
            failure.

    Raises:
        NoResultFound: If there is no such phase.
        ValidationError: If any value fails Pydantic validation.
        IccsValidationError: If `validate_iccs` is True and ICCS construction
            is rejected by the new values.
    """
    from ._iccs import validate_iccs_construction

    updates = {str(name): value for name, value in values.items()}
    logger.debug(f"Setting {updates} for phase {phase_id}.")

    phase = session.exec(
        select(AimbatPhase).where(AimbatPhase.id == phase_id).options(*_phase_loads())
    ).one_or_none()
    if phase is None:
        raise NoResultFound(f"No phase found with ID {phase_id}.")
    if not updates:
        return

    parameters = AimbatPhaseParametersBase.model_validate(
        phase.parameters, update=updates
    )
    if validate_iccs:
        validate_iccs_construction(session, phase, parameters=parameters)

    for name in updates:
        setattr(phase.parameters, name, getattr(parameters, name))
    session.add(phase)
    session.flush()


def get_phase_quality(session: Session, phase_id: UUID) -> SeismogramQualityStats:
    """Get the aggregated quality statistics of a phase's members.

    Raises:
        NoResultFound: If there is no such phase.
    """
    phase = session.exec(
        select(AimbatPhase).where(AimbatPhase.id == phase_id).options(*_phase_loads())
    ).one_or_none()
    if phase is None:
        raise NoResultFound(f"No phase found with ID {phase_id}.")
    return SeismogramQualityStats.from_phase(phase, Validity.read(session, phase_id))


def dump_phase_table(
    session: Session,
    from_read_model: bool = False,
    by_alias: bool = False,
    by_title: bool = False,
    exclude: set[str] | None = None,
    event_id: UUID | None = None,
) -> list[dict[str, Any]]:
    """Dump the phases to a JSON-serialisable list of dicts.

    Args:
        session: Database session.
        from_read_model: Whether to dump from the read model (True) or the ORM model.
        by_alias: Whether to use serialisation aliases for the field names.
        by_title: Whether to use the field title metadata for the field names in the
            output (only applicable when from_read_model is True). Mutually
            exclusive with by_alias.
        exclude: Set of field names to exclude from the output.
        event_id: Event whose phases to dump. All events if `None`.

    Raises:
        ValueError: If both `by_alias` and `by_title` are True.
        ValueError: If `by_title` is True but `from_read_model` is False.
    """
    check_field_name_flags(by_alias, by_title, from_read_model)

    statement = select(AimbatPhase)
    if event_id is not None:
        statement = statement.where(col(AimbatPhase.event_id) == event_id)
    statement = statement.order_by(
        col(AimbatPhase.event_id), col(AimbatPhase.name), col(AimbatPhase.component)
    ).options(
        selectinload(rel(AimbatPhase.parameters)),
        selectinload(rel(AimbatPhase.event)),
        *(undefer_counts(AimbatPhase) if from_read_model else ()),
    )
    phases = session.exec(statement).all()

    if from_read_model:
        reads = [AimbatPhaseRead.from_phase(p, session=session) for p in phases]
        return dump_models(
            reads,
            AimbatPhaseRead,
            by_alias=by_alias,
            by_title=by_title,
            exclude=exclude,
        )
    return dump_models(phases, AimbatPhase, by_alias=by_alias, exclude=exclude)


def dump_phase_parameter_table(
    session: Session,
    by_alias: bool = False,
    by_title: bool = False,
    exclude: set[str] | None = None,
    phase_id: UUID | None = None,
    event_id: UUID | None = None,
) -> list[dict[str, Any]]:
    """Dump the parameters of one phase, of an event's phases, or of every phase.

    Raises:
        ValueError: If both `by_alias` and `by_title` are True.
    """
    check_field_name_flags(by_alias, by_title)

    statement = select(AimbatPhaseParameters).join(AimbatPhase)
    if phase_id is not None:
        statement = statement.where(AimbatPhaseParameters.phase_id == phase_id)
    if event_id is not None:
        statement = statement.where(col(AimbatPhase.event_id) == event_id)
    return dump_models(
        session.exec(statement).all(),
        AimbatPhaseParameters,
        by_alias=by_alias,
        by_title=by_title,
        exclude=exclude,
    )


def dump_phase_quality_table(
    session: Session,
    by_alias: bool = False,
    by_title: bool = False,
    exclude: set[str] | None = None,
    phase_id: UUID | None = None,
    event_id: UUID | None = None,
) -> list[dict[str, Any]]:
    """Dump the aggregated quality of one phase, of an event's phases, or of every phase.

    Raises:
        ValueError: If both `by_alias` and `by_title` are True.
    """
    check_field_name_flags(by_alias, by_title)

    statement = select(AimbatPhase).options(*_phase_loads())
    if phase_id is not None:
        statement = statement.where(AimbatPhase.id == phase_id)
    if event_id is not None:
        statement = statement.where(col(AimbatPhase.event_id) == event_id)
    phases = session.exec(statement).all()
    validity = Validity.read(session, [p.id for p in phases])
    stats = [SeismogramQualityStats.from_phase(p, validity) for p in phases]
    return dump_models(
        stats,
        SeismogramQualityStats,
        by_alias=by_alias,
        by_title=by_title,
        exclude=(exclude or set()) | {"snapshot_id"},
    )
