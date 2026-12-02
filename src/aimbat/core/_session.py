"""Session helpers shared by the core modules."""

from collections import defaultdict
from typing import Any

from sqlalchemy import inspect
from sqlmodel import Session, col, select


def flush_deletes(session: Session) -> None:
    """Flush pending deletes, then reconcile the loaded instances with the database.

    Deletes rely on the database's `ON DELETE CASCADE` and `SET NULL`, which
    the identity map does not see. Instances whose rows the cascade removed are
    expunged, so `session.get` returns `None` for them, and every other
    instance is expired, so the next access reloads what the database now
    holds. Nothing is pending after the flush, so expiring discards no change.
    """
    session.flush()
    _expunge_deleted_rows(session)
    session.expire_all()


def _expunge_deleted_rows(session: Session) -> None:
    """Expunge the loaded instances whose rows no longer exist."""
    loaded: defaultdict[type, dict[object, object]] = defaultdict(dict)
    for state in session.identity_map.all_states():
        if state.identity is not None and (instance := state.obj()) is not None:
            loaded[state.class_][state.identity[0]] = instance
    for model, instances in loaded.items():
        primary_key: Any = col(inspect(model).primary_key[0])
        present = set(
            session.exec(select(primary_key).where(primary_key.in_(instances))).all()
        )
        for identity, instance in instances.items():
            # Expunging cascades along relationships, so a child may be gone.
            if identity not in present and instance in session:
                session.expunge(instance)
