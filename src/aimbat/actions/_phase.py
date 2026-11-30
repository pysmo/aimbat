"""Actions that add, change or delete phases."""

from collections.abc import Mapping, Sequence
from uuid import UUID

from pandas import Timedelta
from sqlalchemy import Engine

from aimbat import core
from aimbat.models import AimbatPhase
from aimbat.types import PhaseParameter

from ._session import discard_cached_iccs_on_failure, open_session, require_ids

__all__ = [
    "add_phase",
    "delete_phases",
    "set_phase_parameters",
    "toggle_phase_completed",
]


def add_phase(
    event_id: UUID, name: str, component: str, *, engine: Engine | None = None
) -> UUID:
    """Add a phase to an event, with a member for each seismogram on its component.

    An automatic snapshot of the new phase is taken.

    Args:
        event_id: ID of the event.
        name: Name of the phase.
        component: Component of the phase.
        engine: Engine to use. Defaults to the project engine.

    Returns:
        The ID of the new phase.

    Raises:
        NoResultFound: If the event does not exist.
        ValidationError: If `name` or `component` is not valid.
        ValueError: If the event already has the phase, or has no seismogram
            on `component`. Nothing is changed.
    """
    with open_session(engine) as session:
        phase = core.add_phase(session, event_id, name, component)
        session.commit()
        return phase.id


def delete_phases(phase_ids: Sequence[UUID], *, engine: Engine | None = None) -> None:
    """Delete phases, together with their parameters, quality and snapshots.

    Initial picks stay.

    Args:
        phase_ids: IDs of the phases to delete.
        engine: Engine to use. Defaults to the project engine.

    Raises:
        NoResultFound: If any of the IDs is not a phase. Nothing is deleted.
    """
    with open_session(engine) as session:
        ids = require_ids(session, AimbatPhase, phase_ids)
        for phase_id in ids:
            core.delete_phase(session, phase_id)
        session.commit()
    for phase_id in ids:
        core.evict_iccs_cache_entry(phase_id)


def set_phase_parameters(
    phase_id: UUID,
    values: Mapping[PhaseParameter, Timedelta | bool | float | int | str],
    *,
    validate_iccs: bool = False,
    engine: Engine | None = None,
) -> None:
    """Set several parameters of a phase, validated as a group.

    Args:
        phase_id: ID of the phase.
        values: New value for each parameter, keyed by parameter name.
        validate_iccs: If True, verify that an ICCS instance can be built
            with the new values before storing them.
        engine: Engine to use. Defaults to the project engine.

    Raises:
        NoResultFound: If the phase does not exist.
        ValidationError: If any value is invalid. Nothing is changed.
        IccsValidationError: If `validate_iccs` is True and no ICCS instance
            can be built with the new values. Nothing is changed.
    """
    with discard_cached_iccs_on_failure(phase_id), open_session(engine) as session:
        core.set_phase_parameters(
            session, phase_id, values, validate_iccs=validate_iccs
        )
        session.commit()


def toggle_phase_completed(phase_id: UUID, *, engine: Engine | None = None) -> bool:
    """Toggle the `completed` flag of a phase.

    Args:
        phase_id: ID of the phase.
        engine: Engine to use. Defaults to the project engine.

    Returns:
        The new value of the flag.

    Raises:
        NoResultFound: If the phase does not exist.
    """
    with open_session(engine) as session:
        completed = core.toggle_phase_completed(session, phase_id)
        session.commit()
    return completed
