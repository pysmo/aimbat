"""Build and run ICCS/MCCC instances for AIMBAT phases, and track their live quality metrics.

Wraps `pysmo.tools.iccs.ICCS` with AIMBAT's database-backed phase and
seismogram parameters. An instance holds the members of one phase that have
an initial pick. `create_iccs_instance` builds an instance for a phase, or
reuses the one held for the most recently used phase, and writes the
instance's CC values to the `iccs_cc` quality field whenever it builds one or
finds a stored value out of date. `run_iccs` and `run_mccc` run the corresponding alignment and picking
algorithms and persist their results.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from threading import Lock
from uuid import UUID

from pandas import Timestamp
from sqlalchemy import event as sa_event
from sqlalchemy.orm import selectinload
from sqlmodel import Session, col, select

from pysmo.tools.iccs import (
    ICCS,
    IccsResult,
    IccsStatus,
    McccResult,
    MiniIccsSeismogram,
)

from aimbat import settings
from aimbat.logger import logger
from aimbat.models import (
    AimbatPhase,
    AimbatPhaseQuality,
    AimbatSeismogramParameters,
    AimbatSeismogramQuality,
    AimbatSnapshot,
)
from aimbat.models._parameters import (
    PHASE_PARAMETER_SPECS,
    SEISMOGRAM_PARAMETER_SPECS,
    AimbatPhaseParametersBase,
    AimbatSeismogramParametersBase,
)
from aimbat.utils import mean_and_sem, rel

from ._loads import phase_loads
from ._phase import initial_picks
from ._validity import PhaseDigests, compute_digests, encode_members, iccs_cc_current

__all__ = [
    "BoundICCS",
    "CcStats",
    "IccsLifecycle",
    "IccsValidationError",
    "NoSeismogramsError",
    "RunSummary",
    "build_iccs_from_snapshot",
    "cc_stats",
    "clear_iccs_cache",
    "create_iccs_instance",
    "current_instance_digest",
    "evict_iccs_cache_entry",
    "ignore_run_summary_warnings",
    "is_cached_iccs",
    "run_iccs",
    "run_mccc",
    "summarise_iccs_result",
    "summarise_mccc_result",
    "validate_iccs_construction",
    "write_back_seismograms",
]


class IccsValidationError(ValueError):
    """Raised when a phase's parameters cannot produce an ICCS instance.

    A `ValueError` subclass, so callers that only care that the parameters
    were rejected can keep catching `ValueError`.
    """


class NoSeismogramsError(RuntimeError):
    """Raised when an ICCS instance is requested for a phase with nothing to align.

    A phase without a member that has an initial pick has no stack, so any
    downstream access to correlation values or the stack would fail deep
    inside pysmo. Callers get this clear, catchable error up front instead.
    """


@dataclass
class BoundICCS:
    """An ICCS instance explicitly bound to a specific phase.

    Use `is_stale` to detect whether a parameter the instance is built from
    has changed (e.g. by a CLI command) since it was created.
    """

    iccs: ICCS
    phase_id: UUID
    instance_digest: str | None
    """Instance digest of the parameters the instance reflects. `None` when
    it does not reflect the live parameters (built from a snapshot)."""

    def is_stale(self, phase_id: UUID, instance_digest: str) -> bool:
        """Return True if this ICCS instance no longer matches the phase.

        An MCCC-only or `min_cc` change does not make it stale (`run_iccs`
        refreshes `min_cc` on the instance per run).

        Args:
            phase_id: The phase to check against.
            instance_digest: The phase's current instance digest.
        """
        return phase_id != self.phase_id or instance_digest != self.instance_digest

    def mark_current(self, session: Session) -> None:
        """Record that the instance reflects the phase's stored parameters.

        Call after writing the instance's own changes to the database.
        """
        self.instance_digest = current_instance_digest(session, self.phase_id)


def current_instance_digest(session: Session, phase_id: UUID) -> str:
    """The instance digest of a phase's stored parameters."""
    return compute_digests(session, phase_id)[phase_id].instance


@dataclass
class IccsLifecycle:
    """Framework-agnostic state and policy for keeping a `BoundICCS` up to date.

    Owns the bound instance plus the bookkeeping needed to create it
    asynchronously without blocking a UI thread: an in-progress guard so
    overlapping creation attempts collapse into one, a one-shot retry flag
    for recovering from a transient failure, and a fallback staleness check
    (the instance digest last seen) for the window before any instance
    exists yet.

    Callers own the actual I/O and threading (reading waveform data, running
    in a background thread, marshalling results back to a UI thread) and
    call the methods here only to record the outcome. See `AimbatTUI`'s
    `_IccsLifecycleMixin` for the reference (Textual-based) caller.
    """

    bound: BoundICCS | None = None
    retry_pending: bool = False
    instance_digest_seen: str | None = None
    aligning: bool = False
    _creating: bool = field(default=False, repr=False, init=False)

    @property
    def ready(self) -> bool:
        """Whether a bound ICCS instance is currently available."""
        return self.bound is not None

    def is_stale(self, phase_id: UUID, instance_digest: str) -> bool:
        """Return True if the bound instance (or lack of one) needs rebuilding.

        Delegates to `BoundICCS.is_stale` when an instance exists, and
        otherwise compares `instance_digest` with the one last recorded via
        `note_checked`.

        Args:
            phase_id: The phase to check against.
            instance_digest: The phase's current instance digest.
        """
        if self.bound is not None:
            return self.bound.is_stale(phase_id, instance_digest)
        return instance_digest != self.instance_digest_seen

    def start_creating(self) -> bool:
        """Begin a creation attempt, discarding any existing bound instance.

        Returns:
            False if a creation attempt is already in progress, in which
            case the caller should skip starting a new one.
        """
        if self._creating:
            return False
        self._creating = True
        self.bound = None
        self.retry_pending = False
        return True

    def mark_aborted(self) -> None:
        """Clear the in-progress flag without arming a retry.

        Use when creation could not even be attempted (e.g. no phase
        selected) rather than when it was attempted and failed.
        """
        self._creating = False

    def mark_failed(self, *, is_retry: bool) -> None:
        """Record a failed creation attempt.

        Args:
            is_retry: Whether this attempt was itself the one-shot retry. A
                retry is not allowed to re-arm itself, so a persistently
                failing phase gets exactly one automatic retry rather than
                retrying forever.
        """
        self._creating = False
        if not is_retry:
            self.retry_pending = True

    def start_aligning(self) -> bool:
        """Begin an alignment run on the bound instance.

        While it runs, the run changes the instance in place, so the caller
        must neither read nor replace the instance until `finish_aligning`.

        Returns:
            False if an alignment is already running, in which case the
            caller should not start another.
        """
        if self.aligning:
            return False
        self.aligning = True
        return True

    def finish_aligning(self) -> None:
        """Record that the alignment run has ended, in any state."""
        self.aligning = False

    def assign(self, bound_iccs: BoundICCS) -> None:
        """Record a newly created instance as ready."""
        self._creating = False
        self.bound = bound_iccs

    def clear(self) -> None:
        """Discard the bound instance without arming a retry.

        Use when the instance is invalidated by something other than a
        failed creation attempt (e.g. its phase was deleted).
        """
        self.bound = None

    def note_checked(self, instance_digest: str) -> None:
        """Record the instance digest observed at a staleness check.

        Only meaningful while `bound` is `None`. Used by `is_stale` to detect
        further changes before a new instance can be created.
        """
        self.instance_digest_seen = instance_digest


@dataclass(frozen=True)
class CcStats:
    """Live CC summary statistics for an ICCS instance.

    `mean_selected`/`sem_selected` are computed from seismograms with
    `select=True` only, `mean_all`/`sem_all` from every seismogram. SEM
    fields are `None` when fewer than two values are available.

    Computed directly from `ICCS.ccs` against the current stack, so it is
    always up to date without a DB round-trip. For the persisted-quality
    equivalent (phase or snapshot scoped, DB-backed), see
    `aimbat.models.SeismogramQualityStats`.
    """

    n_all: int
    mean_all: float | None
    sem_all: float | None
    n_selected: int
    mean_selected: float | None
    sem_selected: float | None


def cc_stats(iccs: ICCS) -> CcStats:
    """Summarise live CC values (mean ± SEM) across all and selected seismograms.

    Uses `ICCS.ccs`, which correlates each seismogram against the current
    stack, so results are always up to date without requiring `iccs()` to
    have been called first.

    Args:
        iccs: ICCS instance.

    Returns:
        CcStats summarising the live CC values.
    """
    ccs = [float(cc) for cc in iccs.ccs]
    selected_ccs = [
        cc for cc, seis in zip(ccs, iccs.seismograms, strict=True) if seis.select
    ]
    mean_all, sem_all = mean_and_sem(ccs)
    mean_selected, sem_selected = mean_and_sem(selected_ccs)
    return CcStats(
        n_all=len(ccs),
        mean_all=mean_all,
        sem_all=sem_all,
        n_selected=len(selected_ccs),
        mean_selected=mean_selected,
        sem_selected=sem_selected,
    )


# The ICCS instance of the most recently used phase, shared with every action
# on that phase. The TUI works on one phase at a time. A caller that switches
# phases, such as the shell with `--phase`, rebuilds on each switch.
_iccs_cache: BoundICCS | None = None
# TUI workers replace and clear the slot from other threads.
_iccs_cache_lock = Lock()


def _cached_iccs(phase_id: UUID) -> BoundICCS | None:
    """The cached ICCS instance, if it belongs to `phase_id`."""
    cached = _iccs_cache
    if cached is not None and cached.phase_id == phase_id:
        return cached
    return None


def _set_cached_iccs(bound: BoundICCS) -> None:
    """Make `bound` the cached ICCS instance."""
    global _iccs_cache
    with _iccs_cache_lock:
        _iccs_cache = bound


def _discard_cached_iccs(bound: BoundICCS) -> None:
    """Clear the cache if `bound` is still the cached ICCS instance."""
    global _iccs_cache
    with _iccs_cache_lock:
        if _iccs_cache is bound:
            _iccs_cache = None


def clear_iccs_cache() -> None:
    """Clear the process-level ICCS cache."""
    global _iccs_cache
    with _iccs_cache_lock:
        _iccs_cache = None


def is_cached_iccs(bound: BoundICCS) -> bool:
    """Whether `bound` is the cached ICCS instance of its phase."""
    return _iccs_cache is bound


def evict_iccs_cache_entry(phase_id: UUID) -> None:
    """Remove one phase's cached ICCS instance, if present.

    Call this whenever a phase is deleted, so its cached waveform data do not
    linger in memory for the rest of the process.

    Args:
        phase_id: ID of the deleted phase.
    """
    cached = _cached_iccs(phase_id)
    if cached is not None:
        _discard_cached_iccs(cached)


_PENDING_KEY = "aimbat_iccs_pending"


def _evict_on_rollback(session: Session, bound: BoundICCS) -> None:
    """Drop `bound` from the cache if `session` rolls back before committing.

    The instance was built on the assumption that its flushed CC values would
    be kept. Once they are discarded, a cache hit would skip the write that
    repopulates them.
    """
    pending: list[BoundICCS] | None = session.info.get(_PENDING_KEY)
    if pending is None:
        pending = session.info[_PENDING_KEY] = []

        def _on_rollback(_session: Session, _previous: object) -> None:
            for item in pending:
                _discard_cached_iccs(item)
            pending.clear()

        def _on_commit(_session: Session) -> None:
            pending.clear()

        sa_event.listen(session, "after_soft_rollback", _on_rollback)
        sa_event.listen(session, "after_commit", _on_commit)
    pending.append(bound)


# AIMBAT parameter field name -> ICCS attribute name, for the parameters ICCS
# knows about.
_ICCS_PHASE_ATTRIBUTES = {
    name: spec.iccs_attribute
    for name, spec in PHASE_PARAMETER_SPECS.items()
    if spec.iccs_attribute is not None
}
_ICCS_SEISMOGRAM_ATTRIBUTES = {
    name: spec.iccs_attribute
    for name, spec in SEISMOGRAM_PARAMETER_SPECS.items()
    if spec.iccs_attribute is not None
}


def _load_phase(session: Session, phase_id: UUID) -> AimbatPhase:
    """Select a phase with its parameters, members and their waveforms, fresh."""
    # pysqlite runs SELECTs outside a transaction, so objects already in the
    # identity map can be older than the rows a digest was computed from.
    return session.exec(
        select(AimbatPhase)
        .where(AimbatPhase.id == phase_id)
        .options(*phase_loads(waveforms=True))
        .execution_options(populate_existing=True)
    ).one()


def _iccs_seismograms(
    members: Sequence[AimbatSeismogramParameters],
    picks: dict[UUID, Timestamp],
    parameters: dict[UUID, AimbatSeismogramParametersBase] | None = None,
) -> list[MiniIccsSeismogram]:
    """ICCS seismograms for the members with an initial pick.

    `parameters` replaces the stored parameters of the members it covers.
    """
    seismograms = []
    for member in members:
        pick = picks.get(member.seismogram_id)
        if pick is None:
            continue
        source = (parameters or {}).get(member.seismogram_id, member)
        seismogram = member.seismogram
        seismograms.append(
            MiniIccsSeismogram(
                begin_time=seismogram.begin_time,
                delta=seismogram.delta,
                data=seismogram.data,
                initial_pick=pick,
                extra={"id": seismogram.id},
                **{
                    attribute: getattr(source, name)
                    for name, attribute in _ICCS_SEISMOGRAM_ATTRIBUTES.items()
                },
            )
        )
    return seismograms


def _build_iccs(
    session: Session,
    phase: AimbatPhase,
    parameters: AimbatPhaseParametersBase | None = None,
    member_parameters: dict[UUID, AimbatSeismogramParametersBase] | None = None,
) -> ICCS:
    """Build an ICCS instance from a phase's parameters and its members.

    Args:
        session: Database session.
        phase: The phase, with its parameters and members loaded.
        parameters: Phase parameters to use instead of the stored ones.
        member_parameters: Parameters to use instead of the stored ones of
            the members they cover, by seismogram ID.

    Raises:
        NoSeismogramsError: If no member of the phase has an initial pick.
    """
    p = parameters or phase.parameters
    seismograms = _iccs_seismograms(
        phase.seismogram_parameters, initial_picks(session, phase), member_parameters
    )
    if not seismograms:
        raise NoSeismogramsError(
            f"Phase {phase.name} ({phase.component}) of event {phase.event_id} "
            + "has no member with an initial pick, so there is nothing to align."
        )
    return ICCS(
        seismograms=seismograms,
        context_width=settings.context_width,
        # Includes `min_cc`, the autoselect threshold. Baked in here and
        # refreshed per run in `run_iccs`. A bare `min_cc` change does not
        # rebuild the instance (it is not in the instance digest).
        **{
            attribute: getattr(p, name)
            for name, attribute in _ICCS_PHASE_ATTRIBUTES.items()
        },
    )


def create_iccs_instance(session: Session, phase: AimbatPhase) -> BoundICCS:
    """Return a BoundICCS instance for the given phase.

    Returns the cached instance when it is still fresh (its instance digest
    equals that of the stored parameters). Otherwise builds a new one and
    updates the cache. Each member's ICCS CC value is written to the live
    quality table on `session`, flushed but not committed, when the instance
    is built and when a stored value is out of date. The caller decides
    whether those values are kept. If `session` rolls back first, a new
    instance is dropped from the cache again.

    `MiniIccsSeismogram` instances are constructed directly from each member,
    passing `data` by reference to the read-only io cache. No waveform data
    are copied.

    Args:
        session: Database session.
        phase: The phase. Only its ID is used.

    Returns:
        BoundICCS instance tied to the phase.

    Raises:
        NoSeismogramsError: If no member of the phase has an initial pick.
    """
    digests = compute_digests(session, phase.id)[phase.id]
    cached = _cached_iccs(phase.id)
    if cached is not None and not cached.is_stale(phase.id, digests.instance):
        logger.debug(f"Returning cached BoundICCS for phase {phase.id}.")
        # A change applied to the cached instance in place (a TUI toggle)
        # leaves its stored CC values out of date.
        if not iccs_cc_current(session, digests):
            _write_iccs_stats(
                session, cached.iccs, digests, _members_by_seismogram(session, phase.id)
            )
        return cached

    phase = _load_phase(session, phase.id)
    logger.debug(f"Creating ICCS instance for phase {phase.id}.")
    bound = BoundICCS(
        iccs=_build_iccs(session, phase),
        phase_id=phase.id,
        instance_digest=digests.instance,
    )
    # Cache only after the stats write succeeds: a half-initialised instance
    # left in the cache would be returned (without re-raising) on the next
    # call and blow up later on first stack access.
    members = {member.seismogram_id: member for member in phase.seismogram_parameters}
    _write_iccs_stats(session, bound.iccs, digests, members)
    _set_cached_iccs(bound)
    _evict_on_rollback(session, bound)
    return bound


def _members_by_seismogram(
    session: Session, phase_id: UUID
) -> dict[UUID, AimbatSeismogramParameters]:
    """The seismogram parameters of a phase's members, with quality, by seismogram ID."""
    members = session.exec(
        select(AimbatSeismogramParameters)
        .where(col(AimbatSeismogramParameters.phase_id) == phase_id)
        .options(selectinload(rel(AimbatSeismogramParameters.quality)))
    ).all()
    return {member.seismogram_id: member for member in members}


def _quality(member: AimbatSeismogramParameters) -> AimbatSeismogramQuality:
    """A member's live quality, created empty if it has none."""
    if member.quality is None:
        member.quality = AimbatSeismogramQuality.model_validate(
            {"seismogram_parameters_id": member.id}
        )
    return member.quality


def _write_iccs_stats(
    session: Session,
    iccs: ICCS,
    digests: PhaseDigests,
    members: dict[UUID, AimbatSeismogramParameters],
) -> None:
    """Write each member's ICCS CC value into the live quality table.

    Writes on the caller's session and flushes, so the values are part of
    whatever transaction the caller is running and are discarded with it if
    the caller rolls back. Each value is stamped with the digest of the stored
    parameters, so the parameters must match `iccs` when this is called.

    Args:
        session: Database session.
        iccs: ICCS instance whose `ccs` values are written.
        digests: Current digests of the phase.
        members: The phase's members, with their quality, by seismogram ID.
    """
    logger.debug(f"Writing ICCS stats for {len(iccs.seismograms)} members.")
    for iccs_seis, cc in zip(iccs.seismograms, iccs.ccs, strict=True):
        seismogram_id = iccs_seis.extra["id"]
        quality = _quality(members[seismogram_id])
        quality.iccs_cc = max(-1.0, min(1.0, float(cc)))
        quality.iccs_fingerprint = digests.seismogram_cc[seismogram_id]
        session.add(quality)
    session.flush()


def _write_mccc_quality(
    session: Session,
    phase_id: UUID,
    iccs: ICCS,
    result: McccResult,
    digests: PhaseDigests,
    members: dict[UUID, AimbatSeismogramParameters],
) -> None:
    """Write MCCC quality results to the live quality tables.

    Sets the phase's RMSE, members and fingerprint, clears the MCCC fields of
    every member of the phase, then writes the metrics of the members
    used in the inversion. A member whose MCCC shift was refused keeps its
    previous pick, so it is marked refused and its error is stored as `NULL`
    rather than the error of the pick it did not receive.

    Writes on the caller's session and flushes. The results are stamped with
    the digest of the stored parameters, so the picks must have been written
    back first.

    Args:
        session: Database session.
        phase_id: ID of the phase that was processed.
        iccs: ICCS instance used for the MCCC run.
        result: McccResult returned by `ICCS.run_mccc`.
        digests: Current digests of the phase.
        members: The phase's members, with their quality, by seismogram ID.
    """
    logger.debug(f"Writing MCCC quality for phase {phase_id}.")
    run_members = {iccs.seismograms[index].extra["id"] for index in result.indices}
    fingerprint = digests.mccc(run_members)

    phase = session.get_one(AimbatPhase, phase_id)
    if phase.quality is None:
        # Through the relationship, so a phase already loaded in this session
        # sees the new record.
        phase.quality = AimbatPhaseQuality.model_validate({"phase_id": phase_id})
    phase_quality = phase.quality
    phase_quality.mccc_rmse = result.rmse
    phase_quality.mccc_members = encode_members(run_members)
    phase_quality.mccc_fingerprint = fingerprint
    session.add(phase_quality)

    for member in members.values():
        quality = member.quality
        if quality is not None:
            quality.mccc_error = None
            quality.mccc_cc_mean = None
            quality.mccc_cc_std = None
            quality.mccc_refused = None
            session.add(quality)

    # CC values are clamped to their valid ranges (mean [0, 1], std >= 0) to
    # absorb floating-point overshoot, matching `_write_iccs_stats`.
    for index, error, cc_mean, cc_std in zip(
        result.indices, result.errors, result.cc_means, result.cc_stds, strict=True
    ):
        refused = index in result.refused
        quality = _quality(members[iccs.seismograms[index].extra["id"]])
        quality.mccc_error = None if refused else error
        quality.mccc_cc_mean = max(0.0, min(1.0, float(cc_mean)))
        quality.mccc_cc_std = max(0.0, float(cc_std))
        quality.mccc_refused = refused
        session.add(quality)

    session.flush()


def build_iccs_from_snapshot(session: Session, snapshot_id: UUID) -> BoundICCS:
    """Build a read-only BoundICCS from a snapshot's parameters and live waveform data.

    Uses the snapshot's phase and member parameters, the live initial picks
    and the live waveform data. Members added after the snapshot was taken
    use their live parameters. No DB writes occur at any point.

    Args:
        session: Database session.
        snapshot_id: ID of the snapshot.

    Returns:
        BoundICCS instance built from the snapshot parameters.

    Raises:
        ValueError: If no snapshot with the given ID is found.
        NoSeismogramsError: If no member of the phase has an initial pick.
    """
    logger.info(f"Building ICCS from snapshot {snapshot_id}.")

    snapshot = session.exec(
        select(AimbatSnapshot)
        .where(AimbatSnapshot.id == snapshot_id)
        .options(
            selectinload(rel(AimbatSnapshot.phase_parameters_snapshot)),
            selectinload(rel(AimbatSnapshot.seismogram_parameters_snapshots)),
        )
    ).one_or_none()
    if snapshot is None:
        raise ValueError(f"Snapshot {snapshot_id} not found.")

    phase = _load_phase(session, snapshot.phase_id)
    iccs = _build_iccs(
        session,
        phase,
        parameters=AimbatPhaseParametersBase.model_validate(
            snapshot.phase_parameters_snapshot
        ),
        member_parameters={
            sp.seismogram_id: AimbatSeismogramParametersBase.model_validate(sp)
            for sp in snapshot.seismogram_parameters_snapshots
        },
    )
    return BoundICCS(iccs=iccs, phase_id=phase.id, instance_digest=None)


def validate_iccs_construction(
    session: Session,
    phase: AimbatPhase,
    parameters: AimbatPhaseParametersBase | None = None,
) -> None:
    """Try to construct an ICCS instance for the phase without caching the result.

    Use this to check whether the phase's current (possibly uncommitted)
    parameters are compatible with ICCS construction before persisting them.
    A phase without a member that has an initial pick has no instance to
    check against, and passes.

    Args:
        session: Database session.
        phase: The phase, with its parameters and members loaded.
        parameters: Phase parameters to use instead of the stored ones.

    Raises:
        IccsValidationError: If the parameters are rejected by ICCS
            construction, with the message of the rejection.
    """
    try:
        _build_iccs(session, phase, parameters=parameters)
    except NoSeismogramsError:
        return
    except ValueError as exc:
        # pysmo's attrs validators and pydantic both reject bad parameter
        # values with a ValueError. Anything else (a missing data source, an
        # AttributeError) is not the parameters' fault and propagates as
        # itself rather than being relabelled.
        logger.exception("ICCS validation failed during parameter check.")
        raise IccsValidationError(str(exc)) from exc


def write_back_seismograms(session: Session, phase_id: UUID, iccs: ICCS) -> None:
    """Write the refined pick, flip and select from an ICCS instance to the members.

    Flushes, the caller commits. If `iccs` is cached and matched the stored
    parameters before the write, its cached digest is updated to match them
    again.

    Args:
        session: Database session.
        phase_id: ID of the phase the instance belongs to.
        iccs: ICCS instance whose seismograms carry seismogram IDs in their
            extra dict.
    """
    _write_back(session, phase_id, iccs, _members_by_seismogram(session, phase_id))


def _write_back(
    session: Session,
    phase_id: UUID,
    iccs: ICCS,
    members: dict[UUID, AimbatSeismogramParameters],
) -> PhaseDigests:
    """Write back as `write_back_seismograms` does, and return the digests after it."""
    logger.debug(f"Writing back {len(iccs.seismograms)} seismogram parameters to DB.")

    bound = _cached_iccs(phase_id)
    if bound is not None and bound.iccs is not iccs:
        bound = None
    was_current = bound is not None and not bound.is_stale(
        phase_id, current_instance_digest(session, phase_id)
    )

    for seis in iccs.seismograms:
        member = members.get(seis.extra["id"])
        if member is not None:
            for name, attribute in _ICCS_SEISMOGRAM_ATTRIBUTES.items():
                setattr(member, name, getattr(seis, attribute))
            session.add(member)
    session.flush()

    digests = compute_digests(session, phase_id)[phase_id]
    if bound is not None and was_current:
        bound.instance_digest = digests.instance
    return digests


@dataclass(frozen=True)
class RunSummary:
    """A one-paragraph account of an ICCS or MCCC run for the user."""

    message: str
    """What the run did, in full sentences."""

    warning: bool
    """Whether the outcome needs the user's attention."""


_WINDOW_DOES_NOT_FIT = (
    "the time window (including its taper ramp) would extend beyond the data"
)


def ignore_run_summary_warnings() -> None:
    """Ignore the pysmo warnings that a `RunSummary` already reports.

    Covers refused ICCS and MCCC shifts and the autoselect fallback. Adds a
    process-wide filter, so call it inside `warnings.catch_warnings()` and
    before any thread that runs ICCS or MCCC starts.
    """
    import warnings

    warnings.filterwarnings(
        "ignore",
        message=r"(ICCS|MCCC) refused|autoselect left no seismograms",
        category=UserWarning,
    )


def _plural(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def summarise_iccs_result(result: IccsResult, n_seismograms: int) -> RunSummary:
    """Describe the outcome of an ICCS run.

    Args:
        result: Result returned by the ICCS run.
        n_seismograms: Number of seismograms in the ICCS instance.

    Returns:
        The summary, flagged as a warning when the run did not converge, moved
        no picks, refused any pick, or had to keep a seismogram selected.
    """
    iterations = _plural(len(result.convergence), "iteration")
    if result.status is IccsStatus.nothing_applied:
        sentences = [
            f"ICCS moved no picks in {iterations} because, for every "
            + f"seismogram, {_WINDOW_DOES_NOT_FIT}. Shorten the time window "
            + "or the taper ramp."
        ]
    else:
        if result.status is IccsStatus.converged:
            sentences = [f"ICCS converged after {iterations}."]
        else:
            sentences = [f"ICCS did not converge after {iterations}."]
        if result.refused:
            n_refused = len(result.refused)
            sentences.append(
                f"In the final iteration, {n_refused} of "
                + f"{_plural(n_seismograms, 'pick')} could not be updated "
                + f"because {_WINDOW_DOES_NOT_FIT}."
            )

    changes = [
        f"{len(indices)} {label}"
        for label, indices in (
            ("flipped", result.flipped),
            ("deselected", result.deselected),
            ("reselected", result.reselected),
        )
        if indices
    ]
    if changes:
        sentences.append(f"Seismograms changed: {', '.join(changes)}.")
    if result.fallback is not None:
        sentences.append(
            "Autoselect would have deselected every seismogram, so the "
            + "best-correlating one was kept selected."
        )

    warning = (
        result.status is not IccsStatus.converged
        or bool(result.refused)
        or result.fallback is not None
    )
    return RunSummary(" ".join(sentences), warning)


def summarise_mccc_result(result: McccResult) -> RunSummary:
    """Describe the outcome of an MCCC run.

    Args:
        result: Result returned by the MCCC run.

    Returns:
        The summary, flagged as a warning when any pick was not refined.
    """
    n_used = len(result.indices)
    n_refused = len(result.refused)
    if not n_refused:
        return RunSummary(f"MCCC refined {_plural(n_used, 'pick')}.", False)
    return RunSummary(
        f"MCCC refined {n_used - n_refused} of {_plural(n_used, 'pick')}. "
        + f"{n_refused} {'was' if n_refused == 1 else 'were'} left unchanged "
        + f"because {_WINDOW_DOES_NOT_FIT}.",
        True,
    )


def _log_summary(
    summary: RunSummary, iccs: ICCS, groups: dict[str, frozenset[int]]
) -> None:
    """Log a run summary, then the IDs of the seismograms in each group."""
    logger.log("WARNING" if summary.warning else "INFO", summary.message)
    for label, indices in groups.items():
        if indices:
            ids = ", ".join(
                str(iccs.seismograms[i].extra["id"]) for i in sorted(indices)
            )
            logger.info(f"{label}: {ids}")


def run_iccs(
    session: Session, phase: AimbatPhase, iccs: ICCS, autoflip: bool, autoselect: bool
) -> IccsResult:
    """Run the Iterative Cross-Correlation and Stack (ICCS) algorithm on a phase.

    Args:
        session: Database session.
        phase: The phase.
        iccs: ICCS instance of the phase.
        autoflip: If True, automatically flip seismograms to maximise cross-correlation.
        autoselect: If True, automatically deselect seismograms whose cross-correlation
            falls below the threshold.

    Returns:
        IccsResult from the algorithm run.
    """

    logger.info(f"Running ICCS (autoflip={autoflip}, autoselect={autoselect}).")

    # `min_cc` is stored on the instance at construction and, unlike the MCCC
    # parameters, is not re-read per call. A bare `min_cc` change does not
    # rebuild the instance (it does not affect the stack), so refresh it here
    # before an autoselect run picks up a stale threshold.
    iccs.min_cc = phase.parameters.min_cc
    result = iccs(autoflip=autoflip, autoselect=autoselect)
    _log_summary(
        summarise_iccs_result(result, len(iccs.seismograms)),
        iccs,
        {
            "ICCS refused picks": result.refused,
            "ICCS flipped": result.flipped,
            "ICCS deselected": result.deselected,
            "ICCS reselected": result.reselected,
        },
    )
    # ICCS writes its own inputs, so the results are stamped after the picks
    # are written back.
    members = _members_by_seismogram(session, phase.id)
    digests = _write_back(session, phase.id, iccs, members)
    _write_iccs_stats(session, iccs, digests, members)
    return result


def run_mccc(
    session: Session, phase: AimbatPhase, iccs: ICCS, all_seismograms: bool
) -> McccResult:
    """Run the Multi-Channel Cross-Correlation (MCCC) algorithm on a phase.

    Args:
        session: Database session.
        phase: The phase.
        iccs: ICCS instance of the phase.
        all_seismograms: If True, include deselected seismograms in the alignment.

    Returns:
        McccResult from the algorithm run.
    """

    logger.info(
        f"Running MCCC for phase {phase.id} (all_seismograms={all_seismograms})."
    )

    result = iccs.run_mccc(
        all_seismograms=all_seismograms,
        min_cc=phase.parameters.mccc_min_cc,
        damping=phase.parameters.mccc_damp,
    )
    _log_summary(
        summarise_mccc_result(result), iccs, {"MCCC refused picks": result.refused}
    )
    # MCCC writes its own inputs, so the results are stamped after the picks
    # are written back.
    members = _members_by_seismogram(session, phase.id)
    digests = _write_back(session, phase.id, iccs, members)
    _write_iccs_stats(session, iccs, digests, members)
    _write_mccc_quality(session, phase.id, iccs, result, digests, members)
    return result
