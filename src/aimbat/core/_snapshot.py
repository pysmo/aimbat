"""Create, restore, and query snapshots of the processing state of a phase.

A snapshot freezes a copy of a phase's parameters and quality, and of the
parameters and quality of each of its members. Only quality that is valid
when the snapshot is taken is frozen, together with its fingerprints, so the
frozen quality can be read as it is. Initial picks are observations and are
not frozen.

A rollback copies the frozen values back into the live records, so a frozen
empty value clears the live one. Validity then judges the restored quality
like any other: it counts while its fingerprints match the current
parameters and initial picks. A member added after the snapshot keeps its
live values.
"""

from collections.abc import Callable, Sequence
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func
from sqlalchemy.exc import NoResultFound
from sqlalchemy.orm import selectinload
from sqlmodel import Session, SQLModel, col, select

from aimbat.logger import logger
from aimbat.models import (
    AimbatPhase,
    AimbatPhaseParametersSnapshot,
    AimbatPhaseQuality,
    AimbatPhaseQualitySnapshot,
    AimbatSeismogram,
    AimbatSeismogramParameters,
    AimbatSeismogramParametersSnapshot,
    AimbatSeismogramQuality,
    AimbatSeismogramQualitySnapshot,
    AimbatSnapshot,
    AimbatSnapshotRead,
    SeismogramQualityStats,
    SnapshotResults,
    SnapshotSeismogramResult,
    undefer_counts,
)
from aimbat.models._parameters import (
    AimbatPhaseParametersBase,
    AimbatSeismogramParametersBase,
)
from aimbat.models._quality import (
    AimbatPhaseQualityBase,
    AimbatSeismogramQualityBase,
)
from aimbat.utils import check_field_name_flags, dump_models, rel

from ._session import flush_deletes
from ._validity import Validity

__all__ = [
    "create_snapshot",
    "delete_snapshot",
    "dump_phase_parameter_snapshot_table",
    "dump_phase_quality_snapshot_table",
    "dump_seismogram_parameter_snapshot_table",
    "dump_seismogram_quality_snapshot_table",
    "dump_snapshot_quality_table",
    "dump_snapshot_results",
    "dump_snapshot_table",
    "get_snapshot_quality",
    "get_snapshots",
    "rollback_to_snapshot",
]


def _values(source: SQLModel | None, base: type[SQLModel]) -> dict[str, Any]:
    """The values of `base`'s fields on `source`, or the defaults if there is none."""
    if source is None:
        return base().model_dump()
    return {name: getattr(source, name) for name in base.model_fields}


def _copy_into(target: SQLModel, source: SQLModel | None, base: type[SQLModel]) -> None:
    """Set `base`'s fields on `target` from `source`, validated."""
    values = base.model_validate(_values(source, base))
    for name in base.model_fields:
        setattr(target, name, getattr(values, name))


_ICCS_QUALITY_FIELDS = frozenset(
    name
    for name in AimbatSeismogramQualityBase.model_fields
    if name.startswith("iccs_")
)
_MCCC_QUALITY_FIELDS = frozenset(
    name
    for name in AimbatSeismogramQualityBase.model_fields
    if name.startswith("mccc_")
)
if _ICCS_QUALITY_FIELDS | _MCCC_QUALITY_FIELDS != set(
    AimbatSeismogramQualityBase.model_fields
):
    raise RuntimeError("Every seismogram quality field must start with iccs_ or mccc_.")


def _valid_quality(
    member: AimbatSeismogramParameters, validity: Validity
) -> dict[str, Any] | None:
    """The valid values of a member's quality, or `None` if none is valid."""
    if member.quality is None:
        return None
    valid: set[str] = set()
    if validity.iccs_cc(member.phase_id, member.seismogram_id):
        valid |= _ICCS_QUALITY_FIELDS
    if validity.mccc_member(member.phase_id, member.seismogram_id):
        valid |= _MCCC_QUALITY_FIELDS
    values = _values(member.quality, AimbatSeismogramQualityBase)
    if all(values[name] is None for name in valid):
        return None
    return {name: values[name] if name in valid else None for name in values}


def create_snapshot(
    session: Session,
    phase: AimbatPhase,
    comment: str | None = None,
    automatic: bool = False,
) -> AimbatSnapshot:
    """Freeze the processing state of a phase.

    The phase's parameters, and the parameters of each member, are copied.
    So is the quality of the phase and of each member, but only the values
    that are valid at the time. Rolling back to a snapshot taken while values
    were out of date therefore clears them, and setting the parameters back
    later does not bring them back. A record without a live counterpart, or
    without a valid value, is frozen empty. Flushes, the caller commits.

    Args:
        session: Database session.
        phase: Phase to freeze.
        comment: Optional comment.
        automatic: Whether the snapshot is taken by AIMBAT, on `phase add`,
            rather than by the user.

    Returns:
        The new snapshot.
    """
    logger.info(
        f"Creating snapshot for phase {phase.id}"
        + (f" with comment '{comment}'" if comment else "")
        + "."
    )

    phase = session.exec(
        select(AimbatPhase)
        .where(AimbatPhase.id == phase.id)
        .options(
            selectinload(rel(AimbatPhase.parameters)),
            selectinload(rel(AimbatPhase.quality)),
            selectinload(rel(AimbatPhase.seismogram_parameters)).selectinload(
                rel(AimbatSeismogramParameters.quality)
            ),
        )
    ).one()

    validity = Validity.read(session, phase.id)
    highest_sequence = session.exec(
        select(func.max(col(AimbatSnapshot.sequence))).where(
            col(AimbatSnapshot.phase_id) == phase.id
        )
    ).one()

    snapshot = AimbatSnapshot.model_validate(
        {
            "id": uuid4(),
            "phase_id": phase.id,
            "sequence": (highest_sequence or 0) + 1,
            "comment": comment,
            "automatic": automatic,
        }
    )
    snapshot.phase_parameters_snapshot = AimbatPhaseParametersSnapshot.model_validate(
        _values(phase.parameters, AimbatPhaseParametersBase)
    )
    if phase.quality is not None and validity.mccc(phase.id):
        snapshot.phase_quality_snapshot = AimbatPhaseQualitySnapshot.model_validate(
            _values(phase.quality, AimbatPhaseQualityBase)
        )
    for member in phase.seismogram_parameters:
        snapshot.seismogram_parameters_snapshots.append(
            AimbatSeismogramParametersSnapshot.model_validate(
                {
                    **_values(member, AimbatSeismogramParametersBase),
                    "seismogram_id": member.seismogram_id,
                }
            )
        )
        quality = _valid_quality(member, validity)
        if quality is not None:
            snapshot.seismogram_quality_snapshots.append(
                AimbatSeismogramQualitySnapshot.model_validate(
                    {**quality, "seismogram_id": member.seismogram_id}
                )
            )

    session.add(snapshot)
    session.flush()
    return snapshot


def rollback_to_snapshot(session: Session, snapshot_id: UUID) -> None:
    """Restore the processing state of a phase from a snapshot.

    The phase's parameters and quality, and the parameters and quality of
    each member frozen in the snapshot, are set to the frozen values. A
    member that is not in the snapshot keeps its live values. Flushes, the
    caller commits.

    Args:
        session: Database session.
        snapshot_id: Snapshot ID.

    Raises:
        NoResultFound: If no snapshot with the given ID is found.
    """
    logger.info(f"Rolling back to snapshot with id={snapshot_id}.")

    snapshot = session.exec(
        select(AimbatSnapshot)
        .where(AimbatSnapshot.id == snapshot_id)
        .options(
            selectinload(rel(AimbatSnapshot.phase)).options(
                selectinload(rel(AimbatPhase.parameters)),
                selectinload(rel(AimbatPhase.quality)),
                selectinload(rel(AimbatPhase.seismogram_parameters)).selectinload(
                    rel(AimbatSeismogramParameters.quality)
                ),
            ),
            selectinload(rel(AimbatSnapshot.phase_parameters_snapshot)),
            selectinload(rel(AimbatSnapshot.phase_quality_snapshot)),
            selectinload(rel(AimbatSnapshot.seismogram_parameters_snapshots)),
            selectinload(rel(AimbatSnapshot.seismogram_quality_snapshots)),
        )
    ).one_or_none()
    if snapshot is None:
        raise NoResultFound(f"No AimbatSnapshot found with {snapshot_id=}")

    phase = snapshot.phase
    _copy_into(
        phase.parameters, snapshot.phase_parameters_snapshot, AimbatPhaseParametersBase
    )
    if phase.quality is None:
        phase.quality = AimbatPhaseQuality.model_validate({"phase_id": phase.id})
    _copy_into(phase.quality, snapshot.phase_quality_snapshot, AimbatPhaseQualityBase)

    live = {member.seismogram_id: member for member in phase.seismogram_parameters}
    frozen_quality = {q.seismogram_id: q for q in snapshot.seismogram_quality_snapshots}
    for frozen in snapshot.seismogram_parameters_snapshots:
        member = live.get(frozen.seismogram_id)
        if member is None:
            continue
        _copy_into(member, frozen, AimbatSeismogramParametersBase)
        if member.quality is None:
            member.quality = AimbatSeismogramQuality.model_validate(
                {"seismogram_parameters_id": member.id}
            )
        _copy_into(
            member.quality,
            frozen_quality.get(frozen.seismogram_id),
            AimbatSeismogramQualityBase,
        )

    session.add(phase)
    session.flush()


def delete_snapshot(session: Session, snapshot_id: UUID) -> None:
    """Delete a snapshot.

    Args:
        session: Database session.
        snapshot_id: Snapshot ID.

    Raises:
        NoResultFound: If no snapshot with the given ID is found.
    """
    logger.info(f"Deleting snapshot {snapshot_id}.")

    snapshot = session.get(AimbatSnapshot, snapshot_id)
    if snapshot is None:
        raise NoResultFound(f"Unable to find snapshot with {snapshot_id=}")

    session.delete(snapshot)
    flush_deletes(session)


def get_snapshots(
    session: Session, phase_id: UUID | None = None, with_counts: bool = False
) -> Sequence[AimbatSnapshot]:
    """Get the snapshots of one phase, or of every phase.

    Args:
        session: Database session.
        phase_id: Phase whose snapshots to get. All phases if `None`.
        with_counts: Whether to load the deferred member counts in the same
            query. Only the table-rendering paths read them.

    Returns:
        Snapshots, ordered by phase and sequence.
    """
    logger.debug("Getting AIMBAT snapshots.")

    statement = select(AimbatSnapshot)
    if phase_id is not None:
        statement = statement.where(AimbatSnapshot.phase_id == phase_id)

    statement = statement.order_by(
        col(AimbatSnapshot.phase_id), col(AimbatSnapshot.sequence)
    ).options(
        selectinload(rel(AimbatSnapshot.phase)),
        selectinload(rel(AimbatSnapshot.phase_parameters_snapshot)),
        selectinload(rel(AimbatSnapshot.seismogram_parameters_snapshots)),
        selectinload(rel(AimbatSnapshot.phase_quality_snapshot)),
        selectinload(rel(AimbatSnapshot.seismogram_quality_snapshots)),
        *(undefer_counts(AimbatSnapshot) if with_counts else ()),
    )

    logger.debug(f"Executing statement to get snapshots: {statement}")
    return session.exec(statement).all()


def dump_snapshot_table(
    session: Session,
    phase_id: UUID | None = None,
    from_read_model: bool = False,
    by_alias: bool = False,
    by_title: bool = False,
    exclude: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Dump snapshot metadata as a list of dicts.

    Args:
        session: Database session.
        phase_id: Phase whose snapshots to dump. All phases if `None`.
        from_read_model: Whether to dump from the read model (True) or the ORM model.
        by_alias: Whether to use serialisation aliases for the field names in the output.
        by_title: Whether to use titles for the field names in the output (only
            applicable when from_read_model is True). Mutually exclusive with by_alias.
        exclude: Set of field names to exclude from the output.

    Returns:
        List of dicts representing the snapshots, built from the read model
        when `from_read_model` is True or from the ORM model otherwise.

    Raises:
        ValueError: If both `by_alias` and `by_title` are True.
        ValueError: If `by_title` is True but `from_read_model` is False.
    """
    logger.debug("Dumping AimbatSnapshot table to json.")

    check_field_name_flags(by_alias, by_title, from_read_model)

    snapshots = get_snapshots(session, phase_id, with_counts=from_read_model)

    if from_read_model:
        snapshots_read = [
            AimbatSnapshotRead.from_snapshot(s, session=session) for s in snapshots
        ]
        return dump_models(
            snapshots_read,
            AimbatSnapshotRead,
            by_alias=by_alias,
            by_title=by_title,
            exclude=exclude,
        )

    return dump_models(snapshots, AimbatSnapshot, by_alias=by_alias, exclude=exclude)


def get_snapshot_quality(session: Session, snapshot_id: UUID) -> SeismogramQualityStats:
    """Get aggregated quality statistics for a snapshot.

    Args:
        session: Database session.
        snapshot_id: UUID of the snapshot.

    Returns:
        Aggregated seismogram quality statistics from the frozen snapshot records.

    Raises:
        NoResultFound: If no snapshot with the given ID is found.
    """
    logger.debug(f"Getting quality stats for snapshot {snapshot_id}.")

    snapshot = session.exec(
        select(AimbatSnapshot)
        .where(AimbatSnapshot.id == snapshot_id)
        .options(
            selectinload(rel(AimbatSnapshot.seismogram_quality_snapshots)),
            selectinload(rel(AimbatSnapshot.phase_quality_snapshot)),
        )
    ).one_or_none()

    if snapshot is None:
        raise NoResultFound(f"No AimbatSnapshot found with id: {snapshot_id}.")

    return SeismogramQualityStats.from_snapshot(snapshot)


def dump_snapshot_quality_table(
    session: Session,
    by_alias: bool = False,
    by_title: bool = False,
    exclude: set[str] | None = None,
    phase_id: UUID | None = None,
) -> list[dict[str, Any]]:
    """Dump snapshot quality statistics to json.

    Args:
        session: Database session.
        by_alias: Whether to use serialisation aliases for the field names.
        by_title: Whether to use the field title metadata for the field names.
            Mutually exclusive with by_alias.
        exclude: Set of field names to exclude from the output.
        phase_id: Phase whose snapshots to dump. All phases if `None`.

    Raises:
        ValueError: If both `by_alias` and `by_title` are True.
    """

    logger.debug("Dumping AIMBAT snapshot quality table to json.")

    check_field_name_flags(by_alias, by_title)

    snapshots = get_snapshots(session, phase_id, with_counts=True)
    stats = [SeismogramQualityStats.from_snapshot(s) for s in snapshots]

    return dump_models(
        stats,
        SeismogramQualityStats,
        by_alias=by_alias,
        by_title=by_title,
        exclude=(exclude or set()) | {"station_id"},
    )


def _dump_snapshot_related_table(
    session: Session,
    model_name: str,
    model: type[Any],
    extract: Callable[[AimbatSnapshot], Sequence[Any]],
    *,
    phase_id: UUID | None = None,
    by_alias: bool = False,
    exclude: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Dump one kind of record nested under snapshots as a list of dicts.

    Args:
        session: Database session.
        model_name: Name of the model being dumped, for the debug log line.
        model: Pydantic model class of the records being dumped.
        extract: Given one snapshot, returns the records of `model` it holds.
        phase_id: Phase whose snapshots to dump. All phases if `None`.
        by_alias: Whether to use serialisation aliases for the field names in the output.
        exclude: Set of field names to exclude from the output.

    Returns:
        List of dicts, one per record returned by `extract`, across all
        matching snapshots.
    """
    logger.debug(f"Dumping {model_name} table to json.")

    snapshots = get_snapshots(session, phase_id)
    records = [record for s in snapshots for record in extract(s)]

    return dump_models(records, model, by_alias=by_alias, exclude=exclude)


def dump_phase_parameter_snapshot_table(
    session: Session,
    phase_id: UUID | None = None,
    by_alias: bool = False,
    exclude: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Dump the frozen phase parameters as a list of dicts.

    Args:
        session: Database session.
        phase_id: Phase whose snapshots to dump. All phases if `None`.
        by_alias: Whether to use serialisation aliases for the field names in the output.
        exclude: Set of field names to exclude from the output.

    Returns:
        List of dicts, one per snapshot.
    """
    return _dump_snapshot_related_table(
        session,
        "AimbatPhaseParametersSnapshot",
        AimbatPhaseParametersSnapshot,
        lambda s: [s.phase_parameters_snapshot],
        phase_id=phase_id,
        by_alias=by_alias,
        exclude=exclude,
    )


def dump_seismogram_parameter_snapshot_table(
    session: Session,
    phase_id: UUID | None = None,
    by_alias: bool = False,
    exclude: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Dump the frozen member parameters as a list of dicts.

    Args:
        session: Database session.
        phase_id: Phase whose snapshots to dump. All phases if `None`.
        by_alias: Whether to use serialisation aliases for the field names in the output.
        exclude: Set of field names to exclude from the output.

    Returns:
        List of dicts, one per frozen member across all matching snapshots.
    """
    return _dump_snapshot_related_table(
        session,
        "AimbatSeismogramParametersSnapshot",
        AimbatSeismogramParametersSnapshot,
        lambda s: s.seismogram_parameters_snapshots,
        phase_id=phase_id,
        by_alias=by_alias,
        exclude=exclude,
    )


def dump_phase_quality_snapshot_table(
    session: Session,
    phase_id: UUID | None = None,
    by_alias: bool = False,
    exclude: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Dump the frozen phase quality as a list of dicts.

    Args:
        session: Database session.
        phase_id: Phase whose snapshots to dump. All phases if `None`.
        by_alias: Whether to use serialisation aliases for the field names in the output.
        exclude: Set of field names to exclude from the output.

    Returns:
        List of dicts, one per snapshot.
    """
    return _dump_snapshot_related_table(
        session,
        "AimbatPhaseQualitySnapshot",
        AimbatPhaseQualitySnapshot,
        lambda s: (
            [s.phase_quality_snapshot] if s.phase_quality_snapshot is not None else []
        ),
        phase_id=phase_id,
        by_alias=by_alias,
        exclude=exclude,
    )


def dump_seismogram_quality_snapshot_table(
    session: Session,
    phase_id: UUID | None = None,
    by_alias: bool = False,
    exclude: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Dump the frozen member quality as a list of dicts.

    Args:
        session: Database session.
        phase_id: Phase whose snapshots to dump. All phases if `None`.
        by_alias: Whether to use serialisation aliases for the field names in the output.
        exclude: Set of field names to exclude from the output.

    Returns:
        List of dicts, one per frozen member across all matching snapshots.
    """
    return _dump_snapshot_related_table(
        session,
        "AimbatSeismogramQualitySnapshot",
        AimbatSeismogramQualitySnapshot,
        lambda s: s.seismogram_quality_snapshots,
        phase_id=phase_id,
        by_alias=by_alias,
        exclude=exclude,
    )


def dump_snapshot_results(
    session: Session,
    snapshot_id: UUID,
    by_alias: bool = False,
) -> dict[str, Any]:
    """Dump the per-member MCCC results of a snapshot as a results envelope.

    Returns a dict with event- and snapshot-level header fields plus a
    `seismograms` list containing one entry per frozen member. Scalars that
    hold for the whole snapshot (`snapshot_id`, `event_id`, `mccc_rmse`)
    appear once in the envelope rather than on every row.

    Args:
        session: Database session.
        snapshot_id: UUID of the snapshot to export results from.
        by_alias: Whether to use camelCase serialisation aliases for field names.

    Returns:
        Dict with header fields and a `seismograms` list.

    Raises:
        NoResultFound: If no snapshot with the given ID is found.
    """
    logger.debug(f"Dumping per-seismogram results for snapshot {snapshot_id}.")

    snapshot = session.exec(
        select(AimbatSnapshot)
        .where(AimbatSnapshot.id == snapshot_id)
        .options(
            selectinload(rel(AimbatSnapshot.phase)).selectinload(
                rel(AimbatPhase.event)
            ),
            selectinload(rel(AimbatSnapshot.phase_quality_snapshot)),
            selectinload(rel(AimbatSnapshot.seismogram_parameters_snapshots)),
            selectinload(rel(AimbatSnapshot.seismogram_quality_snapshots)),
        )
    ).one_or_none()

    if snapshot is None:
        raise NoResultFound(f"No AimbatSnapshot found with id: {snapshot_id}.")

    pq = snapshot.phase_quality_snapshot
    mccc_rmse = pq.mccc_rmse if pq is not None else None

    # Frozen members are resolved against the live seismograms by their stored
    # ID. Some may have been deleted since the snapshot was taken.
    frozen_ids = {ps.seismogram_id for ps in snapshot.seismogram_parameters_snapshots}
    live_seismograms: dict[UUID, AimbatSeismogram] = {}
    if frozen_ids:
        live_seismograms = {
            s.id: s
            for s in session.exec(
                select(AimbatSeismogram)
                .where(col(AimbatSeismogram.id).in_(frozen_ids))
                .options(selectinload(rel(AimbatSeismogram.station)))
            ).all()
        }

    quality_map = {sq.seismogram_id: sq for sq in snapshot.seismogram_quality_snapshots}

    seismograms = [
        SnapshotSeismogramResult.from_snapshot_records(
            param_snap=ps,
            quality_snap=quality_map.get(ps.seismogram_id),
            live_seismogram=live_seismograms.get(ps.seismogram_id),
        )
        for ps in snapshot.seismogram_parameters_snapshots
    ]

    phase = snapshot.phase
    event = phase.event
    results = SnapshotResults(
        snapshot_id=snapshot.id,
        snapshot_time=snapshot.time,
        snapshot_comment=snapshot.comment,
        event_id=event.id,
        event_time=event.time,
        event_latitude=event.latitude,
        event_longitude=event.longitude,
        event_depth=event.depth,
        phase_name=phase.name,
        phase_component=phase.component,
        mccc_rmse=mccc_rmse,
        seismograms=seismograms,
    )

    return results.model_dump(mode="json", by_alias=by_alias)
