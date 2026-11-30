"""Actions that delete initial picks."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import Engine

from aimbat import core
from aimbat.models import AimbatPick

from ._session import open_session, require_ids

__all__ = ["delete_picks"]


def delete_picks(pick_ids: Sequence[UUID], *, engine: Engine | None = None) -> None:
    """Delete initial picks. Seismogram parameters are left as they are.

    The next `add_data` of a pick's data source writes it again.

    Args:
        pick_ids: IDs of the picks to delete.
        engine: Engine to use. Defaults to the project engine.

    Raises:
        NoResultFound: If any of the IDs is not a pick. Nothing is deleted.
    """
    with open_session(engine) as session:
        for pick_id in require_ids(session, AimbatPick, pick_ids):
            core.delete_pick(session, pick_id)
        session.commit()
