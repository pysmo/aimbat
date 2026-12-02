"""ICCS on a phase: the instance cache, snapshots, and how runs affect quality."""

import pytest
from pandas import Timedelta
from sqlalchemy import Engine
from sqlmodel import Session, col, select

from aimbat.core import (
    NoSeismogramsError,
    add_phase,
    build_iccs_from_snapshot,
    cc_stats,
    clear_iccs_cache,
    create_iccs_instance,
    evict_iccs_cache_entry,
    initial_picks,
    is_cached_iccs,
    rollback_to_snapshot,
    run_iccs,
    run_mccc,
)
from aimbat.core import _iccs as core_iccs
from aimbat.core._iccs import current_instance_digest
from aimbat.core._snapshot import create_snapshot
from aimbat.core._validity import Validity
from aimbat.models import (
    AimbatEvent,
    AimbatPhase,
    AimbatPhaseQuality,
    AimbatSeismogramParameters,
    AimbatSeismogramQuality,
)


def _phase(session: Session, index: int = 0) -> AimbatPhase:
    """The phase P on Z of a loaded event, added and committed if needed."""
    event_id = session.exec(
        select(AimbatEvent.id).order_by(col(AimbatEvent.time))
    ).all()[index]
    phase = session.exec(
        select(AimbatPhase).where(AimbatPhase.event_id == event_id)
    ).first()
    if phase is None:
        phase = add_phase(session, event_id, "P", "Z")
        session.commit()
    return phase


def _nudge(session: Session, phase: AimbatPhase) -> AimbatSeismogramParameters:
    """Move the first member's refined pick 0.1 s from its effective pick."""
    member = phase.seismogram_parameters[0]
    pick = member.refined_pick or initial_picks(session, phase)[member.seismogram_id]
    member.refined_pick = pick + Timedelta(seconds=0.1)
    session.commit()
    return member


def _iccs_ccs(session: Session) -> dict[object, float | None]:
    return {
        q.seismogram_parameters_id: q.iccs_cc
        for q in session.exec(select(AimbatSeismogramQuality)).all()
    }


@pytest.fixture(autouse=True)
def _empty_cache() -> None:
    clear_iccs_cache()


class TestIccsMcccInterplay:
    def test_moved_pick_leaves_mccc_out_of_date(self, loaded_session: Session) -> None:
        phase = _phase(loaded_session)
        bound = create_iccs_instance(loaded_session, phase)
        run_mccc(loaded_session, phase, bound.iccs, all_seismograms=False)
        assert Validity.read(loaded_session, phase.id).mccc(phase.id)

        _nudge(loaded_session, phase)
        bound = create_iccs_instance(loaded_session, phase)
        run_iccs(loaded_session, phase, bound.iccs, autoflip=False, autoselect=False)

        assert not Validity.read(loaded_session, phase.id).mccc(phase.id)

    def test_run_without_change_keeps_mccc_values(
        self, loaded_session: Session
    ) -> None:
        phase = _phase(loaded_session)
        bound = create_iccs_instance(loaded_session, phase)
        run_iccs(loaded_session, phase, bound.iccs, autoflip=False, autoselect=False)
        if phase.quality is None:
            phase.quality = AimbatPhaseQuality.model_validate({"phase_id": phase.id})
        phase.quality.mccc_rmse = Timedelta(seconds=0.01)
        for member in phase.seismogram_parameters:
            assert member.quality is not None
            member.quality.mccc_cc_mean = 0.99
        loaded_session.commit()

        bound = create_iccs_instance(loaded_session, phase)
        run_iccs(loaded_session, phase, bound.iccs, autoflip=False, autoselect=False)

        assert phase.quality.mccc_rmse == Timedelta(seconds=0.01)
        assert all(
            m.quality is not None and m.quality.mccc_cc_mean == 0.99
            for m in phase.seismogram_parameters
        )

    def test_moved_pick_leaves_every_iccs_cc_out_of_date(
        self, loaded_session: Session
    ) -> None:
        phase = _phase(loaded_session)
        bound = create_iccs_instance(loaded_session, phase)
        run_iccs(loaded_session, phase, bound.iccs, autoflip=False, autoselect=False)
        assert _nudge(loaded_session, phase).select

        validity = Validity.read(loaded_session, phase.id)
        assert not any(
            validity.iccs_cc(phase.id, m.seismogram_id)
            for m in phase.seismogram_parameters
        )

    def test_run_refreshes_min_cc(self, loaded_session: Session) -> None:
        """A `min_cc` change does not rebuild the instance, so the run reads it."""
        phase = _phase(loaded_session)
        bound = create_iccs_instance(loaded_session, phase)
        assert bound.iccs.min_cc == phase.parameters.min_cc

        phase.parameters.min_cc = 0.123
        loaded_session.commit()

        assert not bound.is_stale(
            phase.id, current_instance_digest(loaded_session, phase.id)
        )
        run_iccs(loaded_session, phase, bound.iccs, autoflip=False, autoselect=True)
        assert bound.iccs.min_cc == 0.123


class TestCcStats:
    def test_counts_and_selection(self, loaded_session: Session) -> None:
        iccs = create_iccs_instance(loaded_session, _phase(loaded_session)).iccs
        stats = cc_stats(iccs)
        assert stats.n_all == len(iccs.seismograms)
        assert stats.n_selected == sum(1 for s in iccs.seismograms if s.select)
        assert stats.mean_all is not None
        assert -1.0 <= stats.mean_all <= 1.0

        iccs.seismograms[0].select = False
        iccs.clear_cache()
        assert cc_stats(iccs).n_selected == stats.n_selected - 1

    def test_sem_is_none_for_single_value(self, loaded_session: Session) -> None:
        iccs = create_iccs_instance(loaded_session, _phase(loaded_session)).iccs
        for i, seismogram in enumerate(iccs.seismograms):
            seismogram.select = i == 0
        iccs.clear_cache()
        stats = cc_stats(iccs)
        assert stats.n_selected == 1
        assert stats.mean_selected is not None
        assert stats.sem_selected is None


class TestNoMemberWithAPick:
    @staticmethod
    def _unpicked(session: Session) -> AimbatPhase:
        """A phase whose members have no initial pick of its name."""
        event_id = session.exec(select(AimbatEvent.id)).first()
        assert event_id is not None
        return add_phase(session, event_id, "PKP", "Z")

    def test_raises(self, loaded_session: Session) -> None:
        with pytest.raises(NoSeismogramsError):
            create_iccs_instance(loaded_session, self._unpicked(loaded_session))

    def test_does_not_poison_the_cache(self, loaded_session: Session) -> None:
        """A failed build leaves nothing cached, so the next call raises again."""
        phase = self._unpicked(loaded_session)
        with pytest.raises(NoSeismogramsError):
            create_iccs_instance(loaded_session, phase)
        with pytest.raises(NoSeismogramsError):
            create_iccs_instance(loaded_session, phase)


class TestCacheEviction:
    def test_another_phase_replaces_the_instance(self, loaded_session: Session) -> None:
        first, second = (_phase(loaded_session, i) for i in range(2))

        create_iccs_instance(loaded_session, first)
        bound = create_iccs_instance(loaded_session, second)

        assert core_iccs._cached_iccs(first.id) is None
        assert is_cached_iccs(bound)

    def test_evicting_another_phase_keeps_the_instance(
        self, loaded_session: Session
    ) -> None:
        first, second = (_phase(loaded_session, i) for i in range(2))

        bound = create_iccs_instance(loaded_session, first)
        evict_iccs_cache_entry(second.id)

        assert is_cached_iccs(bound)


class TestCachedInstanceAfterWriteBack:
    def test_run_keeps_the_cached_instance(self, loaded_session: Session) -> None:
        phase = _phase(loaded_session)
        bound = create_iccs_instance(loaded_session, phase)
        run_iccs(loaded_session, phase, bound.iccs, autoflip=False, autoselect=False)
        assert create_iccs_instance(loaded_session, phase) is bound

    def test_rollback_after_run_rebuilds(self, loaded_session: Session) -> None:
        """Rolling back must not return the instance with the aligned picks."""
        phase = _phase(loaded_session)
        bound = create_iccs_instance(loaded_session, phase)
        snapshot = create_snapshot(loaded_session, phase)

        run_iccs(loaded_session, phase, bound.iccs, autoflip=False, autoselect=False)
        rollback_to_snapshot(loaded_session, snapshot.id)

        rebuilt = create_iccs_instance(loaded_session, phase)
        assert rebuilt is not bound
        assert all(s.refined_pick is None for s in rebuilt.iccs.seismograms)

    def test_hit_rewrites_cc_values_after_an_in_place_toggle(
        self, loaded_session: Session
    ) -> None:
        """A toggle applied to the cached instance and marked current refreshes `iccs_cc`."""
        phase = _phase(loaded_session)
        bound = create_iccs_instance(loaded_session, phase)
        member = phase.seismogram_parameters[0]
        member.select = not member.select
        loaded_session.commit()
        seismogram = next(
            s for s in bound.iccs.seismograms if s.extra["id"] == member.seismogram_id
        )
        seismogram.select = member.select
        bound.iccs.clear_cache()
        bound.mark_current(loaded_session)

        assert create_iccs_instance(loaded_session, phase) is bound
        validity = Validity.read(loaded_session, phase.id)
        assert all(
            validity.iccs_cc(phase.id, s.extra["id"]) for s in bound.iccs.seismograms
        )

    def test_outside_change_is_not_marked_current(
        self, loaded_session: Session
    ) -> None:
        phase = _phase(loaded_session)
        bound = create_iccs_instance(loaded_session, phase)
        phase.parameters.window_pre = phase.parameters.window_pre - Timedelta(seconds=1)
        loaded_session.commit()

        run_iccs(loaded_session, phase, bound.iccs, autoflip=False, autoselect=False)

        assert create_iccs_instance(loaded_session, phase) is not bound


class TestBuildIccsFromSnapshot:
    def test_uses_frozen_phase_parameters(self, loaded_session: Session) -> None:
        phase = _phase(loaded_session)
        window_pre = phase.parameters.window_pre
        snapshot = create_snapshot(loaded_session, phase)
        phase.parameters.window_pre = window_pre - Timedelta(seconds=1)
        loaded_session.commit()

        bound = build_iccs_from_snapshot(loaded_session, snapshot.id)
        assert bound.iccs.window_pre == window_pre

    def test_uses_frozen_member_parameters(self, loaded_session: Session) -> None:
        phase = _phase(loaded_session)
        member = phase.seismogram_parameters[0]
        selected = member.select
        snapshot = create_snapshot(loaded_session, phase)
        member.select = not selected
        loaded_session.commit()

        bound = build_iccs_from_snapshot(loaded_session, snapshot.id)
        frozen = next(
            s for s in bound.iccs.seismograms if s.extra["id"] == member.seismogram_id
        )
        assert frozen.select == selected


class TestQualityWriteTransaction:
    """Quality writes belong to the caller's transaction."""

    def test_iccs_cc_is_discarded_when_the_caller_rolls_back(
        self, loaded_engine: Engine
    ) -> None:
        with Session(loaded_engine) as session:
            phase = _phase(session)
            create_iccs_instance(session, phase)
            assert any(cc is not None for cc in _iccs_ccs(session).values())
            session.rollback()

        with Session(loaded_engine) as session:
            assert all(cc is None for cc in _iccs_ccs(session).values())

    def test_rollback_evicts_the_instance(self, loaded_engine: Engine) -> None:
        """A rolled-back build is not served from the cache afterwards."""
        with Session(loaded_engine) as session:
            phase = _phase(session)
            create_iccs_instance(session, phase)
            assert core_iccs._cached_iccs(phase.id) is not None
            session.rollback()
            assert core_iccs._cached_iccs(phase.id) is None

            create_iccs_instance(session, phase)
            session.commit()

        with Session(loaded_engine) as session:
            assert any(cc is not None for cc in _iccs_ccs(session).values())

    def test_commit_keeps_the_instance_cached(self, loaded_engine: Engine) -> None:
        with Session(loaded_engine) as session:
            phase = _phase(session)
            create_iccs_instance(session, phase)
            session.commit()
            session.rollback()
            assert core_iccs._cached_iccs(phase.id) is not None

    def test_rollback_keeps_another_phase_cached(self, loaded_engine: Engine) -> None:
        """A rollback evicts only the instance its own session built."""
        with Session(loaded_engine) as setup:
            first, second = (_phase(setup, i).id for i in range(2))

        with Session(loaded_engine) as rolled_back:
            create_iccs_instance(rolled_back, rolled_back.get_one(AimbatPhase, first))
            with Session(loaded_engine) as committed:
                bound = create_iccs_instance(
                    committed, committed.get_one(AimbatPhase, second)
                )
                committed.commit()
            rolled_back.rollback()

        assert is_cached_iccs(bound)

    def test_failed_mccc_quality_write_rolls_back_the_picks(
        self, loaded_engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failure partway through `run_mccc` leaves nothing half-written."""
        with Session(loaded_engine) as session:
            phase = _phase(session)
            create_iccs_instance(session, phase)
            session.commit()
            before = _iccs_ccs(session)
            picks_before = {
                m.seismogram_id: m.refined_pick for m in phase.seismogram_parameters
            }
        assert any(cc is not None for cc in before.values())

        def _boom(*args: object, **kwargs: object) -> None:
            raise RuntimeError("quality write failed")

        monkeypatch.setattr(core_iccs, "_write_mccc_quality", _boom)
        clear_iccs_cache()
        with Session(loaded_engine) as session:
            phase = _phase(session)
            iccs = create_iccs_instance(session, phase).iccs
            with pytest.raises(RuntimeError, match="quality write failed"):
                run_mccc(session, phase, iccs, all_seismograms=True)

        with Session(loaded_engine) as session:
            phase = _phase(session)
            assert {
                m.seismogram_id: m.refined_pick for m in phase.seismogram_parameters
            } == picks_before
            assert _iccs_ccs(session) == before
