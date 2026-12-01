"""Snapshots of a phase: what is frozen, and what a rollback restores."""

import pytest
from pandas import Timedelta
from project_db import T0, make_event, make_pick, make_seismogram
from sqlmodel import Session

from aimbat.core import add_phase, create_member_parameters
from aimbat.core._snapshot import create_snapshot, rollback_to_snapshot
from aimbat.core._validity import Validity, compute_digests, encode_members
from aimbat.models import (
    AimbatPhase,
    AimbatPhaseQuality,
    AimbatSeismogramParameters,
    AimbatSeismogramParametersRead,
    AimbatSeismogramQuality,
)


def _member(phase: AimbatPhase, seismogram_id: object) -> AimbatSeismogramParameters:
    return next(
        m for m in phase.seismogram_parameters if m.seismogram_id == seismogram_id
    )


def _stamp_mccc(session: Session, phase: AimbatPhase) -> None:
    """Store MCCC results for a run over every member, stamped as MCCC would."""
    members = [m.seismogram_id for m in phase.seismogram_parameters]
    digests = compute_digests(session, phase.id)[phase.id]
    if phase.quality is None:
        phase.quality = AimbatPhaseQuality.model_validate({"phase_id": phase.id})
    phase.quality.mccc_rmse = Timedelta(seconds=0.01)
    phase.quality.mccc_members = encode_members(members)
    phase.quality.mccc_fingerprint = digests.mccc(members)
    for member in phase.seismogram_parameters:
        assert member.quality is not None
        member.quality.mccc_cc_mean = 0.8
    session.flush()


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
        members = {m.seismogram_id for m in phase.seismogram_parameters}
        assert {
            f.seismogram_id for f in snapshot.seismogram_parameters_snapshots
        } == members
        assert {
            q.seismogram_id for q in snapshot.seismogram_quality_snapshots
        } == members
        for frozen in snapshot.seismogram_quality_snapshots:
            live = _member(phase, frozen.seismogram_id).quality
            assert live is not None
            assert frozen.iccs_fingerprint == live.iccs_fingerprint

    def test_freezes_valid_mccc_results(
        self, session: Session, phase: AimbatPhase
    ) -> None:
        _stamp_mccc(session, phase)
        snapshot = create_snapshot(session, phase)
        assert snapshot.phase_quality_snapshot is not None
        assert snapshot.phase_quality_snapshot.mccc_rmse == Timedelta(seconds=0.01)
        assert {
            q.seismogram_id: q.mccc_cc_mean
            for q in snapshot.seismogram_quality_snapshots
        } == {m.seismogram_id: 0.8 for m in phase.seismogram_parameters}

    def test_does_not_freeze_invalid_values(
        self, session: Session, phase: AimbatPhase
    ) -> None:
        _stamp_mccc(session, phase)
        phase.parameters.window_post = phase.parameters.window_post + Timedelta(1, "s")
        session.flush()
        snapshot = create_snapshot(session, phase)
        assert snapshot.phase_quality_snapshot is None
        assert snapshot.seismogram_quality_snapshots == []

    def test_freezes_valid_cc_values_without_invalid_mccc_results(
        self, session: Session, phase: AimbatPhase
    ) -> None:
        _stamp_mccc(session, phase)
        phase.parameters.mccc_damp = phase.parameters.mccc_damp + 0.1
        session.flush()
        snapshot = create_snapshot(session, phase)
        assert snapshot.phase_quality_snapshot is None
        assert {q.seismogram_id for q in snapshot.seismogram_quality_snapshots} == {
            m.seismogram_id for m in phase.seismogram_parameters
        }
        for frozen in snapshot.seismogram_quality_snapshots:
            assert frozen.iccs_cc == 0.9
            assert frozen.iccs_fingerprint is not None
            assert frozen.mccc_cc_mean is None

    def test_does_not_freeze_results_of_a_member_outside_the_run(
        self, session: Session, phase: AimbatPhase
    ) -> None:
        _stamp_mccc(session, phase)
        late = make_seismogram(session, phase.event, "CCC")
        create_member_parameters(session, phase)
        session.refresh(phase)
        member = _member(phase, late.id)
        member.quality = AimbatSeismogramQuality.model_validate(
            {"seismogram_parameters_id": member.id, "mccc_cc_mean": 0.1}
        )
        session.flush()
        snapshot = create_snapshot(session, phase)
        frozen = {q.seismogram_id for q in snapshot.seismogram_quality_snapshots}
        assert late.id not in frozen
        assert frozen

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
        _stamp_mccc(session, phase)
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

    def test_member_added_after_the_snapshot_has_no_valid_mccc_results(
        self, session: Session, phase: AimbatPhase
    ) -> None:
        _stamp_mccc(session, phase)
        snapshot = create_snapshot(session, phase)
        late = make_seismogram(session, phase.event, "CCC")
        pick = make_pick(session, late, "P")
        create_member_parameters(session, phase)
        session.refresh(phase)
        member = _member(phase, late.id)
        member.quality = AimbatSeismogramQuality.model_validate(
            {"seismogram_parameters_id": member.id}
        )
        _stamp_mccc(session, phase)

        rollback_to_snapshot(session, snapshot.id)
        session.delete(pick)
        session.flush()
        validity = Validity.read(session, phase.id)
        assert validity.mccc(phase.id)
        assert not validity.mccc_member(phase.id, late.id)
        assert member.quality is not None
        assert member.quality.mccc_cc_mean == 0.8
        read = AimbatSeismogramParametersRead.from_parameters(member, None, validity)
        assert read.mccc_cc_mean is None
