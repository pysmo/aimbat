"""Snapshots of a phase: what is frozen, and what a rollback restores."""

import pytest
from pandas import Timedelta
from phase_db import T0, db, make_event, make_pick, make_seismogram, session
from sqlmodel import Session

from aimbat.core import add_phase, create_member_parameters
from aimbat.core._snapshot import create_snapshot, rollback_to_snapshot
from aimbat.core._validity import Validity, compute_digests
from aimbat.models import (
    AimbatPhase,
    AimbatSeismogramParameters,
    AimbatSeismogramQuality,
)

__all__ = ["db", "session"]


def _member(phase: AimbatPhase, seismogram_id: object) -> AimbatSeismogramParameters:
    return next(
        m for m in phase.seismogram_parameters if m.seismogram_id == seismogram_id
    )


@pytest.fixture
def phase(session: Session) -> AimbatPhase:
    """A phase P on Z with two picked members, CC values stamped as ICCS would."""
    ev = make_event(session)
    for name in ("AAA", "BBB"):
        make_pick(session, make_seismogram(session, ev, name), "P")
    phase = add_phase(session, ev.id, "P", "Z")
    session.refresh(phase)
    digests = compute_digests(session, phase.id)[phase.id]
    for member in phase.seismogram_parameters:
        member.quality = AimbatSeismogramQuality.model_validate(
            {
                "seismogram_parameters_id": member.id,
                "iccs_cc": 0.9,
                "iccs_fingerprint": digests.seismogram_cc[member.seismogram_id],
            }
        )
    session.flush()
    return phase


class TestCreateSnapshot:
    def test_phase_add_takes_an_automatic_snapshot(self, phase: AimbatPhase) -> None:
        (snapshot,) = phase.snapshots
        assert snapshot.automatic
        assert snapshot.sequence == 1

    def test_freezes_every_member_with_its_fingerprint(
        self, session: Session, phase: AimbatPhase
    ) -> None:
        snapshot = create_snapshot(session, phase)
        assert {f.seismogram_id for f in snapshot.seismogram_parameters_snapshots} == {
            m.seismogram_id for m in phase.seismogram_parameters
        }
        for frozen in snapshot.seismogram_quality_snapshots:
            live = _member(phase, frozen.seismogram_id).quality
            assert live is not None
            assert frozen.iccs_fingerprint == live.iccs_fingerprint

    def test_freezes_invalid_values_too(
        self, session: Session, phase: AimbatPhase
    ) -> None:
        phase.parameters.window_post = phase.parameters.window_post + Timedelta(1, "s")
        session.flush()
        snapshot = create_snapshot(session, phase)
        assert all(q.iccs_cc == 0.9 for q in snapshot.seismogram_quality_snapshots)

    def test_sequence_counts_per_phase(
        self, session: Session, phase: AimbatPhase
    ) -> None:
        assert create_snapshot(session, phase).sequence == 2
        other = add_phase(session, phase.event_id, "pP", "Z")
        assert other.snapshots[0].sequence == 1


class TestRollback:
    def test_restores_parameters_and_quality(
        self, session: Session, phase: AimbatPhase
    ) -> None:
        snapshot = create_snapshot(session, phase)
        member = phase.seismogram_parameters[0]
        window_post = phase.parameters.window_post
        phase.parameters.window_post = window_post + Timedelta(1, "s")
        member.flip = True
        assert member.quality is not None
        member.quality.iccs_cc = 0.1
        session.flush()

        rollback_to_snapshot(session, snapshot.id)
        assert phase.parameters.window_post == window_post
        assert member.flip is False
        assert member.quality.iccs_cc == 0.9

    def test_restores_mccc_refused(self, session: Session, phase: AimbatPhase) -> None:
        member = phase.seismogram_parameters[0]
        assert member.quality is not None
        member.quality.mccc_refused = True
        session.flush()
        snapshot = create_snapshot(session, phase)
        member.quality.mccc_refused = None
        session.flush()
        rollback_to_snapshot(session, snapshot.id)
        assert member.quality.mccc_refused is True

    def test_restored_quality_is_valid_with_unchanged_picks(
        self, session: Session, phase: AimbatPhase
    ) -> None:
        snapshot = create_snapshot(session, phase)
        phase.parameters.window_post = phase.parameters.window_post + Timedelta(1, "s")
        session.flush()
        rollback_to_snapshot(session, snapshot.id)
        validity = Validity.read(session, phase.id)
        assert all(
            validity.iccs_cc(phase.id, m.seismogram_id)
            for m in phase.seismogram_parameters
        )

    def test_restored_quality_is_invalid_after_an_initial_pick_changed(
        self, session: Session, phase: AimbatPhase
    ) -> None:
        snapshot = create_snapshot(session, phase)
        member = phase.seismogram_parameters[0]
        member.seismogram.picks[0].time = T0 + Timedelta(seconds=61)
        session.flush()
        rollback_to_snapshot(session, snapshot.id)
        assert not Validity.read(session, phase.id).iccs_cc(
            phase.id, member.seismogram_id
        )

    def test_frozen_empty_quality_clears_live_quality(
        self, session: Session, phase: AimbatPhase
    ) -> None:
        (automatic,) = phase.snapshots
        rollback_to_snapshot(session, automatic.id)
        assert all(
            m.quality is not None and m.quality.iccs_cc is None
            for m in phase.seismogram_parameters
        )

    def test_member_added_after_the_snapshot_keeps_its_values(
        self, session: Session, phase: AimbatPhase
    ) -> None:
        snapshot = create_snapshot(session, phase)
        late = make_seismogram(session, phase.event, "CCC")
        create_member_parameters(session, phase)
        session.refresh(phase)
        member = _member(phase, late.id)
        member.flip = True
        session.flush()
        rollback_to_snapshot(session, snapshot.id)
        assert member.flip is True
