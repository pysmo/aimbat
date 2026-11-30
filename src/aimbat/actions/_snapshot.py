"""Actions that create, restore or delete snapshots."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import Engine

from aimbat import core
from aimbat.models import AimbatSnapshot

from ._session import open_session, require_ids

__all__ = ["create_snapshot", "delete_snapshots", "rollback_to_snapshot"]


def create_snapshot(
    phase_id: UUID,
    comment: str | None = None,
    *,
    engine: Engine | None = None,
) -> UUID:
    """Record the current processing state of a phase.

    Args:
        phase_id: ID of the phase.
        comment: Comment to store with the snapshot.
        engine: Engine to use. Defaults to the project engine.

    Returns:
        The ID of the new snapshot.

    Raises:
        NoResultFound: If the phase does not exist.
    """
    with open_session(engine) as session:
        phase = core.get_phase(session, phase_id)
        snapshot = core.create_snapshot(session, phase, comment)
        session.commit()
        return snapshot.id


def rollback_to_snapshot(snapshot_id: UUID, *, engine: Engine | None = None) -> None:
    """Restore the processing state recorded in a snapshot.

    Args:
        snapshot_id: ID of the snapshot.
        engine: Engine to use. Defaults to the project engine.

    Raises:
        NoResultFound: If the snapshot does not exist.
    """
    with open_session(engine) as session:
        core.rollback_to_snapshot(session, snapshot_id)
        session.commit()


def delete_snapshots(
    snapshot_ids: Sequence[UUID], *, engine: Engine | None = None
) -> None:
    """Delete snapshots.

    Args:
        snapshot_ids: IDs of the snapshots to delete.
        engine: Engine to use. Defaults to the project engine.

    Raises:
        NoResultFound: If any of the IDs is not a snapshot. Nothing is deleted.
    """
    with open_session(engine) as session:
        for snapshot_id in require_ids(session, AimbatSnapshot, snapshot_ids):
            core.delete_snapshot(session, snapshot_id)
        session.commit()
